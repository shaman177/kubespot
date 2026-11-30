package reclaimer

import (
	"context"
	"encoding/json"
	"fmt"
	"log"
	"sort"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/google/uuid"
	corev1 "k8s.io/api/core/v1"
	policyv1 "k8s.io/api/policy/v1"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"k8s.io/client-go/kubernetes"

	"github.com/shaman177/kubespot/scheduler-go/internal/clients"
	"github.com/shaman177/kubespot/scheduler-go/internal/config"
	"github.com/shaman177/kubespot/scheduler-go/internal/placement"
)

var protectedNamespaces = map[string]bool{
	"kube-system":        true,
	"kubespot":           true,
	"monitoring":         true,
	"local-path-storage": true,
}

type VictimCandidate struct {
	Pod            *corev1.Pod
	Namespace      string
	Name           string
	NodeName       string
	Priority       int
	Checkpointable bool
	Interruptible  bool
	CPUCores       float64
	MemoryMB       float64
	Deadline       string
	Cost           float64
}

type ReclamationPlan struct {
	TargetNode string
	Victims    []VictimCandidate
}

type Controller struct {
	Cfg         config.Settings
	Kube        kubernetes.Interface
	Safety      *clients.SafetyClient
	Backend     *clients.BackendClient
	EvictFunc   func(ctx context.Context, pod *corev1.Pod) error
	Logger      *log.Logger
	PollStep    time.Duration
	mu          sync.Mutex
	recentPods  map[string]time.Time
}

func NewController(
	cfg config.Settings,
	kube kubernetes.Interface,
	safety *clients.SafetyClient,
	backend *clients.BackendClient,
	logger *log.Logger,
) *Controller {
	c := &Controller{
		Cfg:        cfg,
		Kube:       kube,
		Safety:     safety,
		Backend:    backend,
		Logger:     logger,
		PollStep:   2 * time.Second,
		recentPods: make(map[string]time.Time),
	}
	c.EvictFunc = c.defaultEvict
	return c
}

func IsCriticalPendingPod(pod *corev1.Pod, schedulerName string) bool {
	if pod.Spec.SchedulerName != schedulerName || pod.Spec.NodeName != "" || pod.Status.Phase != corev1.PodPending {
		return false
	}
	class := strings.ToLower(metaVal(pod, "kubespot.io/class"))
	if class == "critical" {
		return true
	}
	if p, err := strconv.Atoi(metaVal(pod, "kubespot.io/priority")); err == nil && p >= 80 {
		return true
	}
	return false
}

// RankVictims returns eligible batch pods sorted by:
// checkpointable first -> lowest priority -> lowest interruption cost -> smallest resource footprint.
func RankVictims(podsOnNode []*corev1.Pod) []VictimCandidate {
	out := make([]VictimCandidate, 0)
	for _, p := range podsOnNode {
		if p.DeletionTimestamp != nil {
			continue
		}
		if p.Status.Phase == corev1.PodSucceeded || p.Status.Phase == corev1.PodFailed {
			continue
		}
		if protectedNamespaces[p.Namespace] {
			continue
		}
		// Never evict DaemonSet pods or mirror static pods
		for _, ref := range p.OwnerReferences {
			if ref.Kind == "DaemonSet" || ref.Kind == "Node" {
				goto skipPod
			}
		}

		{
			class := strings.ToLower(metaVal(p, "kubespot.io/class"))
			if class == "" {
				class = "batch"
			}
			if class == "critical" {
				continue
			}
			intRaw := metaVal(p, "kubespot.io/interruptible")
			interruptible := !strings.EqualFold(intRaw, "false")
			if !interruptible {
				continue
			}
			checkpointable := strings.EqualFold(metaVal(p, "kubespot.io/checkpointable"), "true")
			prio := 10
			if v, err := strconv.Atoi(metaVal(p, "kubespot.io/priority")); err == nil {
				prio = v
			}
			req := placement.RequestedResources(p)
			cost := float64(prio)
			if !checkpointable {
				cost += 50.0
			}
			out = append(out, VictimCandidate{
				Pod:            p,
				Namespace:      p.Namespace,
				Name:           p.Name,
				NodeName:       p.Spec.NodeName,
				Priority:       prio,
				Checkpointable: checkpointable,
				Interruptible:  interruptible,
				CPUCores:       req.CPUCores,
				MemoryMB:       req.MemoryMB,
				Deadline:       metaVal(p, "kubespot.io/deadline"),
				Cost:           cost,
			})
		}
	skipPod:
	}

	sort.Slice(out, func(i, j int) bool {
		if out[i].Checkpointable != out[j].Checkpointable {
			return out[i].Checkpointable
		}
		if out[i].Priority != out[j].Priority {
			return out[i].Priority < out[j].Priority
		}
		if out[i].Cost != out[j].Cost {
			return out[i].Cost < out[j].Cost
		}
		return out[i].Namespace+"/"+out[i].Name < out[j].Namespace+"/"+out[j].Name
	})
	return out
}

// PlanForPod finds the lowest-cost node & victim subset to make room for a critical pod.
func PlanForPod(nodes []corev1.Node, pods []*corev1.Pod, criticalPod *corev1.Pod) *ReclamationPlan {
	byNode := map[string][]*corev1.Pod{}
	for i := range pods {
		p := pods[i]
		if p.Spec.NodeName != "" {
			byNode[p.Spec.NodeName] = append(byNode[p.Spec.NodeName], p)
		}
	}

	// Only trigger reclamation if no node currently satisfies capacity
	for i := range nodes {
		if placement.NodeFilterReason(&nodes[i], criticalPod, byNode[nodes[i].Name]) == "" {
			return nil
		}
	}

	var bestPlan *ReclamationPlan
	bestCost := 1e18

	for i := range nodes {
		node := &nodes[i]
		if node.Spec.Unschedulable || !placement.NodeIsReady(node) || len(placement.UntoleratedTaints(node, criticalPod)) > 0 {
			continue
		}
		ranked := RankVictims(byNode[node.Name])
		if len(ranked) == 0 {
			continue
		}
		selected := make([]VictimCandidate, 0)
		remaining := append([]*corev1.Pod(nil), byNode[node.Name]...)
		totalCost := 0.0

		for _, victim := range ranked {
			selected = append(selected, victim)
			totalCost += victim.Cost
			remaining = removePod(remaining, victim.Namespace, victim.Name)
			if placement.CapacityReason(node, criticalPod, remaining) == "" {
				if totalCost < bestCost {
					bestCost = totalCost
					bestPlan = &ReclamationPlan{
						TargetNode: node.Name,
						Victims:    selected,
					}
				}
				break
			}
		}
	}
	return bestPlan
}

func (c *Controller) ReconcileOnce(ctx context.Context) (int, error) {
	podList, err := c.Kube.CoreV1().Pods("").List(ctx, metav1.ListOptions{})
	if err != nil {
		return 0, err
	}
	nodeList, err := c.Kube.CoreV1().Nodes().List(ctx, metav1.ListOptions{})
	if err != nil {
		return 0, err
	}
	allPods := make([]*corev1.Pod, 0, len(podList.Items))
	for i := range podList.Items {
		allPods = append(allPods, &podList.Items[i])
	}

	reclaimed := 0
	for _, pod := range allPods {
		if !IsCriticalPendingPod(pod, c.Cfg.SchedulerName) {
			continue
		}
		key := pod.Namespace + "/" + pod.Name
		c.mu.Lock()
		last, ok := c.recentPods[key]
		if ok && time.Since(last) < 20*time.Second {
			c.mu.Unlock()
			continue
		}
		c.recentPods[key] = time.Now()
		c.mu.Unlock()

		plan := PlanForPod(nodeList.Items, allPods, pod)
		if plan == nil || len(plan.Victims) == 0 {
			continue
		}
		if err := c.executePlan(ctx, pod, plan); err == nil {
			reclaimed++
		}
	}
	return reclaimed, nil
}

func (c *Controller) Run(ctx context.Context) error {
	c.logJSON("info", "", fmt.Sprintf("Reclamation controller watching critical Pending pods (schedulerName=%s)", c.Cfg.SchedulerName))
	for {
		if _, err := c.ReconcileOnce(ctx); err != nil {
			c.logJSON("warn", "", fmt.Sprintf("reconcile error: %v", err))
		}
		select {
		case <-ctx.Done():
			return nil
		case <-time.After(c.Cfg.ReclaimPollInterval):
		}
	}
}

func (c *Controller) executePlan(ctx context.Context, criticalPod *corev1.Pod, plan *ReclamationPlan) error {
	actionID := "reclaim-" + uuid.NewString()[:10]
	cid := uuid.NewString()
	targetWorkload := criticalPod.Namespace + "/" + criticalPod.Name
	req := placement.RequestedResources(criticalPod)

	victimPayloads := make([]map[string]any, 0, len(plan.Victims))
	victimNames := make([]string, 0, len(plan.Victims))
	for _, v := range plan.Victims {
		victimNames = append(victimNames, v.Namespace+"/"+v.Name)
		victimPayloads = append(victimPayloads, map[string]any{
			"namespace":      v.Namespace,
			"name":           v.Name,
			"workload_class": "batch",
			"priority":       v.Priority,
			"interruptible":  v.Interruptible,
			"checkpointable": v.Checkpointable,
			"deadline_at":    v.Deadline,
		})
	}

	if c.Backend != nil {
		_ = c.Backend.CreateAction(map[string]any{
			"action_id":           actionID,
			"correlation_id":      cid,
			"action_type":         "reclaim",
			"source_component":    "reclaimer",
			"target_workload":     targetWorkload,
			"target_node":         plan.TargetNode,
			"requested_resources": map[string]any{"cpu_cores": req.CPUCores, "memory_mb": req.MemoryMB, "victims": victimNames},
			"status":              "proposed",
			"timeline": []map[string]any{
				{"step": "proposed", "ts": time.Now().UTC().Format(time.RFC3339), "detail": fmt.Sprintf("Ranked %d victim(s) on %s: %s", len(victimNames), plan.TargetNode, strings.Join(victimNames, ", "))},
			},
		}, cid)
	}

	// Validate via Safety Engine
	if c.Safety != nil {
		valResp, err := c.Safety.Validate(clients.ValidateRequest{
			ActionID:      actionID,
			CorrelationID: cid,
			ActionType:    "reclaim",
			Source:        "reclaimer",
			TargetNode:    plan.TargetNode,
			Workload: map[string]any{
				"namespace":      criticalPod.Namespace,
				"name":           criticalPod.Name,
				"workload_class": "critical",
			},
			Victims: victimPayloads,
			Context: map[string]any{"dry_run": c.Cfg.DryRun},
		}, cid)
		if err != nil {
			c.patchAction(actionID, cid, "failed", "safety_unavailable", err.Error(), "validation_failed", err.Error())
			return err
		}
		if valResp.Verdict != "approved" {
			c.patchAction(actionID, cid, "rejected", valResp.ReasonCode, valResp.Message, "rejected", valResp.Message)
			return fmt.Errorf("safety rejected reclamation: %s", valResp.Message)
		}
		c.patchAction(actionID, cid, "approved", valResp.ReasonCode, valResp.Message, "approved", valResp.Message)
	}

	if c.Cfg.DryRun {
		c.patchAction(actionID, cid, "executed", "dry_run", "dry-run skipped eviction", "dry_run", "dry-run complete")
		return nil
	}

	// Evict via Kubernetes Eviction API (respects PDBs & grace periods)
	for _, v := range plan.Victims {
		if v.Checkpointable {
			c.logJSON("info", cid, fmt.Sprintf("Checkpointable workload %s/%s flagged before eviction", v.Namespace, v.Name))
		}
		if err := c.EvictFunc(ctx, v.Pod); err != nil {
			c.patchAction(actionID, cid, "failed", "eviction_failed", err.Error(), "eviction_failed", fmt.Sprintf("failed evicting %s/%s: %v", v.Namespace, v.Name, err))
			return err
		}
	}
	c.patchAction(actionID, cid, "validated", "evicted", "Eviction API accepted all victims", "evicted", fmt.Sprintf("Evicted %s via Eviction API", strings.Join(victimNames, ", ")))

	// Verify capacity was really released on target node
	if err := c.verifyCapacityReleased(ctx, plan.TargetNode, criticalPod); err != nil {
		c.patchAction(actionID, cid, "failed", "capacity_release_timeout", err.Error(), "verify_timeout", err.Error())
		return err
	}

	c.patchAction(actionID, cid, "executed", "capacity_released", "Verified capacity released on "+plan.TargetNode, "verified", "Confirmed "+plan.TargetNode+" has sufficient capacity for "+targetWorkload)
	c.logJSON("info", cid, fmt.Sprintf("Reclaimed capacity on %s for %s by evicting %s", plan.TargetNode, targetWorkload, strings.Join(victimNames, ", ")))
	return nil
}

func (c *Controller) defaultEvict(ctx context.Context, pod *corev1.Pod) error {
	eviction := &policyv1.Eviction{
		ObjectMeta: metav1.ObjectMeta{
			Name:      pod.Name,
			Namespace: pod.Namespace,
		},
	}
	return c.Kube.CoreV1().Pods(pod.Namespace).EvictV1(ctx, eviction)
}

func (c *Controller) verifyCapacityReleased(ctx context.Context, nodeName string, criticalPod *corev1.Pod) error {
	deadline := time.Now().Add(c.Cfg.ReclaimVerifyTimeout)
	for {
		node, err := c.Kube.CoreV1().Nodes().Get(ctx, nodeName, metav1.GetOptions{})
		if err == nil {
			pods, perr := c.Kube.CoreV1().Pods("").List(ctx, metav1.ListOptions{
				FieldSelector: "spec.nodeName=" + nodeName,
			})
			if perr == nil {
				active := make([]*corev1.Pod, 0, len(pods.Items))
				for i := range pods.Items {
					p := &pods.Items[i]
					if p.DeletionTimestamp == nil && p.Spec.NodeName == nodeName {
						active = append(active, p)
					}
				}
				if placement.CapacityReason(node, criticalPod, active) == "" {
					return nil
				}
			}
		}
		if time.Now().After(deadline) {
			return fmt.Errorf("timed out waiting for capacity release on %s", nodeName)
		}
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-time.After(c.PollStep):
		}
	}
}

func (c *Controller) patchAction(actionID, cid, status, reasonCode, reason, step, detail string) {
	if c.Backend == nil {
		return
	}
	_ = c.Backend.UpdateAction(actionID, map[string]any{
		"status":             status,
		"safety_reason_code": reasonCode,
		"safety_reason":      reason,
		"timeline_step": map[string]any{
			"step":   step,
			"ts":     time.Now().UTC().Format(time.RFC3339),
			"detail": detail,
		},
	}, cid)
}

func (c *Controller) logJSON(level, cid, msg string) {
	if c.Logger == nil {
		return
	}
	entry := map[string]string{
		"ts":      time.Now().UTC().Format(time.RFC3339Nano),
		"level":   strings.ToUpper(level),
		"service": "reclaimer",
		"message": msg,
	}
	if cid != "" {
		entry["correlation_id"] = cid
	}
	b, _ := json.Marshal(entry)
	c.Logger.Println(string(b))
}

func metaVal(pod *corev1.Pod, key string) string {
	if pod.Annotations != nil {
		if v, ok := pod.Annotations[key]; ok {
			return v
		}
	}
	if pod.Labels != nil {
		if v, ok := pod.Labels[key]; ok {
			return v
		}
	}
	return ""
}

func removePod(list []*corev1.Pod, ns, name string) []*corev1.Pod {
	out := make([]*corev1.Pod, 0, len(list))
	for _, p := range list {
		if p.Namespace == ns && p.Name == name {
			continue
		}
		out = append(out, p)
	}
	return out
}
