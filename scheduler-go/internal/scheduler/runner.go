package scheduler

import (
	"context"
	"encoding/json"
	"fmt"
	"log"
	"strings"
	"sync"
	"time"

	"github.com/google/uuid"
	corev1 "k8s.io/api/core/v1"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"k8s.io/client-go/kubernetes"

	"github.com/shaman177/kubespot/scheduler-go/internal/clients"
	"github.com/shaman177/kubespot/scheduler-go/internal/config"
	"github.com/shaman177/kubespot/scheduler-go/internal/placement"
	"github.com/shaman177/kubespot/scheduler-go/internal/scoring"
)

const (
	CPUNowQuery  = `100 - (avg by (instance) (rate(node_cpu_seconds_total{mode="idle"}[1m])) * 100)`
	CPU1mQuery   = `100 - (avg by (instance) (rate(node_cpu_seconds_total{mode="idle"}[1m] offset 1m)) * 100)`
	CPU5mQuery   = `100 - (avg by (instance) (rate(node_cpu_seconds_total{mode="idle"}[5m])) * 100)`
	RAMQuery     = `node_memory_MemAvailable_bytes / 1024 / 1024`
	MemPctQuery  = `100 * (1 - (node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes))`
	RetrySeconds = 30.0
)

type FilteredNode struct {
	NodeName string `json:"node_name"`
	Reason   string `json:"reason"`
}

type DecisionRecord struct {
	DecisionID    string                   `json:"decision_id"`
	CorrelationID string                   `json:"correlation_id"`
	CreatedAt     string                   `json:"created_at"`
	PodNamespace  string                   `json:"pod_namespace"`
	PodName       string                   `json:"pod_name"`
	Status        string                   `json:"status"`
	SelectedNode  *string                  `json:"selected_node"`
	WinningScore  *float64                 `json:"winning_score"`
	ScoringMode   string                   `json:"scoring_mode"`
	TieBreakRule  string                   `json:"tie_break_rule"`
	SafetyVerdict string                   `json:"safety_verdict"`
	SafetyReason  string                   `json:"safety_reason,omitempty"`
	Candidates    []scoring.CandidateScore `json:"candidates"`
	FilteredOut   []FilteredNode           `json:"filtered_out"`
	DurationMS    float64                  `json:"duration_ms"`
}

type Runner struct {
	Cfg      config.Settings
	Kube     kubernetes.Interface
	ML       *clients.MLClient
	Safety   *clients.SafetyClient
	Backend  *clients.BackendClient
	Prom     *clients.PrometheusClient
	Binder   func(ctx context.Context, pod *corev1.Pod, nodeName string) error
	Logger   *log.Logger
	mu       sync.Mutex
	lastSel  map[string]time.Time
	attempts map[string]time.Time
}

func NewRunner(
	cfg config.Settings,
	kube kubernetes.Interface,
	ml *clients.MLClient,
	safety *clients.SafetyClient,
	backend *clients.BackendClient,
	prom *clients.PrometheusClient,
	logger *log.Logger,
) *Runner {
	r := &Runner{
		Cfg:      cfg,
		Kube:     kube,
		ML:       ml,
		Safety:   safety,
		Backend:  backend,
		Prom:     prom,
		Logger:   logger,
		lastSel:  make(map[string]time.Time),
		attempts: make(map[string]time.Time),
	}
	r.Binder = r.defaultBind
	return r
}

func (r *Runner) IsTargetPod(pod *corev1.Pod) bool {
	return pod.Spec.SchedulerName == r.Cfg.SchedulerName &&
		pod.Spec.NodeName == "" &&
		pod.Status.Phase == corev1.PodPending
}

func (r *Runner) defaultBind(ctx context.Context, pod *corev1.Pod, nodeName string) error {
	latest, err := r.Kube.CoreV1().Pods(pod.Namespace).Get(ctx, pod.Name, metav1.GetOptions{})
	if err != nil {
		return err
	}
	if latest.Spec.NodeName != "" || latest.Status.Phase != corev1.PodPending {
		return fmt.Errorf("pod %s/%s is no longer Pending and unbound", pod.Namespace, pod.Name)
	}
	binding := &corev1.Binding{
		ObjectMeta: metav1.ObjectMeta{Name: pod.Name, Namespace: pod.Namespace},
		Target: corev1.ObjectReference{
			Kind:       "Node",
			APIVersion: "v1",
			Name:       nodeName,
		},
	}
	return r.Kube.CoreV1().Pods(pod.Namespace).Bind(ctx, binding, metav1.CreateOptions{})
}

func (r *Runner) ScheduleOnce(ctx context.Context) ([]DecisionRecord, error) {
	podList, err := r.Kube.CoreV1().Pods("").List(ctx, metav1.ListOptions{
		FieldSelector: "status.phase=Pending",
	})
	if err != nil {
		return nil, err
	}
	records := make([]DecisionRecord, 0)
	for i := range podList.Items {
		pod := &podList.Items[i]
		if !r.IsTargetPod(pod) {
			continue
		}
		key := string(pod.UID)
		if key == "" {
			key = pod.Namespace + "/" + pod.Name
		}
		r.mu.Lock()
		last, seen := r.attempts[key]
		if seen && time.Since(last).Seconds() < RetrySeconds {
			r.mu.Unlock()
			continue
		}
		r.attempts[key] = time.Now()
		r.mu.Unlock()

		rec := r.PickAndBind(ctx, pod)
		records = append(records, rec)
	}
	return records, nil
}

func (r *Runner) Run(ctx context.Context) error {
	r.logJSON("info", "", fmt.Sprintf("Watching Pending pods with schedulerName=%s (dry_run=%v)", r.Cfg.SchedulerName, r.Cfg.DryRun))
	for {
		if _, err := r.ScheduleOnce(ctx); err != nil {
			r.logJSON("warn", "", fmt.Sprintf("ScheduleOnce error: %v", err))
		}
		watcher, err := r.Kube.CoreV1().Pods("").Watch(ctx, metav1.ListOptions{
			FieldSelector:  "status.phase=Pending",
			TimeoutSeconds: int64Ptr(120),
		})
		if err != nil {
			select {
			case <-ctx.Done():
				return nil
			case <-time.After(5 * time.Second):
				continue
			}
		}
		ch := watcher.ResultChan()
	watchLoop:
		for {
			select {
			case <-ctx.Done():
				watcher.Stop()
				return nil
			case ev, ok := <-ch:
				if !ok {
					break watchLoop
				}
				pod, ok := ev.Object.(*corev1.Pod)
				if !ok || !r.IsTargetPod(pod) {
					continue
				}
				key := string(pod.UID)
				if key == "" {
					key = pod.Namespace + "/" + pod.Name
				}
				r.mu.Lock()
				last, seen := r.attempts[key]
				if seen && time.Since(last).Seconds() < RetrySeconds {
					r.mu.Unlock()
					continue
				}
				r.attempts[key] = time.Now()
				r.mu.Unlock()
				r.PickAndBind(ctx, pod)
			}
		}
		watcher.Stop()
	}
}

func (r *Runner) PickAndBind(ctx context.Context, pod *corev1.Pod) DecisionRecord {
	start := time.Now()
	now := start.UTC()
	decisionID := "dec-" + uuid.NewString()[:12]
	cid := uuid.NewString()

	allNodes, err := r.Kube.CoreV1().Nodes().List(ctx, metav1.ListOptions{})
	if err != nil {
		rec := DecisionRecord{
			DecisionID:    decisionID,
			CorrelationID: cid,
			CreatedAt:     now.Format(time.RFC3339),
			PodNamespace:  pod.Namespace,
			PodName:       pod.Name,
			Status:        "error",
			ScoringMode:   "fallback",
			TieBreakRule:  "no_candidates",
			SafetyVerdict: "rejected",
			SafetyReason:  err.Error(),
			DurationMS:    scoring.Round2(float64(time.Since(start).Milliseconds())),
		}
		r.publishDecision(rec)
		return rec
	}

	allPods, _ := r.Kube.CoreV1().Pods("").List(ctx, metav1.ListOptions{})
	byNode := map[string][]*corev1.Pod{}
	if allPods != nil {
		for i := range allPods.Items {
			p := &allPods.Items[i]
			if p.Spec.NodeName != "" {
				byNode[p.Spec.NodeName] = append(byNode[p.Spec.NodeName], p)
			}
		}
	}

	var cpuNowMap, cpu1mMap, cpu5mMap, ramMap, memPctMap map[string]float64
	if r.Prom != nil {
		cpuNowMap = r.Prom.Query(CPUNowQuery)
		cpu1mMap = r.Prom.Query(CPU1mQuery)
		cpu5mMap = r.Prom.Query(CPU5mQuery)
		ramMap = r.Prom.Query(RAMQuery)
		memPctMap = r.Prom.Query(MemPctQuery)
	}

	candidates := make([]scoring.CandidateScore, 0, len(allNodes.Items))
	filtered := make([]FilteredNode, 0)
	nodeByName := make(map[string]*corev1.Node, len(allNodes.Items))

	for i := range allNodes.Items {
		node := &allNodes.Items[i]
		nodeByName[node.Name] = node
		ip := placement.NodeInternalIP(node)
		if reason := placement.NodeFilterReason(node, pod, byNode[node.Name]); reason != "" {
			filtered = append(filtered, FilteredNode{NodeName: node.Name, Reason: reason})
			continue
		}
		candidates = append(candidates, r.scoreNode(node, ip, pod, byNode[node.Name], cpuNowMap, cpu1mMap, cpu5mMap, ramMap, memPctMap, cid, now))
	}

	r.mu.Lock()
	best, tieInfo := scoring.ChooseBestNode(candidates, r.lastSel)
	r.mu.Unlock()

	rec := DecisionRecord{
		DecisionID:    decisionID,
		CorrelationID: cid,
		CreatedAt:     now.Format(time.RFC3339),
		PodNamespace:  pod.Namespace,
		PodName:       pod.Name,
		Status:        "unschedulable",
		ScoringMode:   "fallback",
		TieBreakRule:  tieInfo.Rule,
		SafetyVerdict: "approved",
		Candidates:    candidates,
		FilteredOut:   filtered,
	}

	if best == nil {
		rec.SafetyVerdict = "rejected"
		rec.SafetyReason = "no candidate nodes passed placement filters"
		rec.DurationMS = scoring.Round2(float64(time.Since(start).Milliseconds()))
		r.publishDecision(rec)
		return rec
	}

	rec.SelectedNode = &best.NodeName
	rec.WinningScore = &best.SuitabilityScore
	rec.ScoringMode = best.ScoringMode

	// Validate chosen placement through the deterministic Safety Engine
	if r.Safety != nil {
		chosenNode := nodeByName[best.NodeName]
		alloc := placement.AllocatableResources(chosenNode)
		used := placement.UsedResources(byNode[best.NodeName])
		req := placement.RequestedResources(pod)
		wClass := "batch"
		if pod.Labels != nil && pod.Labels["kubespot.io/class"] != "" {
			wClass = pod.Labels["kubespot.io/class"]
		} else if pod.Annotations != nil && pod.Annotations["kubespot.io/class"] != "" {
			wClass = pod.Annotations["kubespot.io/class"]
		}

		valResp, err := r.Safety.Validate(clients.ValidateRequest{
			ActionID:      "act-" + decisionID,
			CorrelationID: cid,
			ActionType:    "schedule",
			Source:        "scheduler",
			TargetNode:    best.NodeName,
			Workload: map[string]any{
				"namespace":            pod.Namespace,
				"name":                 pod.Name,
				"workload_class":       wClass,
				"cpu_requested_cores":  req.CPUCores,
				"memory_requested_mb":  req.MemoryMB,
			},
			RequestedResources: map[string]any{
				"cpu_cores": req.CPUCores,
				"memory_mb": req.MemoryMB,
			},
			Context: map[string]any{
				"node_roles":            placement.NodeRoles(chosenNode),
				"current_cpu_pct":       best.CPUNow,
				"current_memory_pct":    100.0 * (used.MemoryMB / maxFloat(alloc.MemoryMB, 1.0)),
				"allocatable_cpu_cores": alloc.CPUCores,
				"used_cpu_cores":        used.CPUCores,
				"allocatable_memory_mb": alloc.MemoryMB,
				"used_memory_mb":        used.MemoryMB,
			},
		}, cid)
		if err != nil {
			// Safety service unreachable: fail closed for safety-critical reservations?
			// Actually check local capacity already passed, log warning and reject if strict or allow?
			// Architecture rule: Safety Engine validates EVERY action.
			rec.Status = "safety_unavailable"
			rec.SafetyVerdict = "rejected"
			rec.SafetyReason = fmt.Sprintf("safety validation unreachable: %v", err)
			rec.DurationMS = scoring.Round2(float64(time.Since(start).Milliseconds()))
			r.publishDecision(rec)
			return rec
		}
		rec.SafetyVerdict = valResp.Verdict
		rec.SafetyReason = valResp.Message
		if valResp.Verdict != "approved" {
			rec.Status = "rejected"
			rec.DurationMS = scoring.Round2(float64(time.Since(start).Milliseconds()))
			r.publishDecision(rec)
			return rec
		}
	}

	if r.Cfg.DryRun {
		rec.Status = "dry_run"
		rec.DurationMS = scoring.Round2(float64(time.Since(start).Milliseconds()))
		r.publishDecision(rec)
		return rec
	}

	if err := r.Binder(ctx, pod, best.NodeName); err != nil {
		rec.Status = "bind_failed"
		rec.SafetyReason = err.Error()
		rec.DurationMS = scoring.Round2(float64(time.Since(start).Milliseconds()))
		r.publishDecision(rec)
		return rec
	}

	r.mu.Lock()
	r.lastSel[best.NodeName] = time.Now()
	r.mu.Unlock()

	rec.Status = "scheduled"
	rec.DurationMS = scoring.Round2(float64(time.Since(start).Milliseconds()))
	r.logJSON("info", cid, fmt.Sprintf("Bound %s/%s -> %s (score=%.2f, mode=%s)", pod.Namespace, pod.Name, best.NodeName, best.SuitabilityScore, best.ScoringMode))
	r.publishDecision(rec)
	return rec
}

func (r *Runner) scoreNode(
	node *corev1.Node,
	ip string,
	pod *corev1.Pod,
	podsOnNode []*corev1.Pod,
	cpuNowMap, cpu1mMap, cpu5mMap, ramMap, memPctMap map[string]float64,
	cid string,
	now time.Time,
) scoring.CandidateScore {
	alloc := placement.AllocatableResources(node)
	used := placement.UsedResources(podsOnNode)

	cpuNow := 15.0
	if alloc.CPUCores > 0 {
		cpuNow = scoring.ClampPct((used.CPUCores / alloc.CPUCores) * 100.0)
	}
	if r.Prom != nil {
		if v, ok := r.Prom.Lookup(cpuNowMap, ip, node.Name); ok {
			cpuNow = v
		}
	}

	cpu1m := cpuNow
	if r.Prom != nil {
		if v, ok := r.Prom.Lookup(cpu1mMap, ip, node.Name); ok {
			cpu1m = v
		}
	}
	cpu5m := cpuNow
	if r.Prom != nil {
		if v, ok := r.Prom.Lookup(cpu5mMap, ip, node.Name); ok {
			cpu5m = v
		}
	}

	ramAvail := maxFloat(alloc.MemoryMB-used.MemoryMB, 2048.0)
	if alloc.MemoryMB > 0 {
		ramAvail = maxFloat(alloc.MemoryMB-used.MemoryMB, 0.0)
	}
	if r.Prom != nil {
		if v, ok := r.Prom.Lookup(ramMap, ip, node.Name); ok {
			ramAvail = v
		}
	}

	memNowPct := 30.0
	if alloc.MemoryMB > 0 {
		memNowPct = scoring.ClampPct((used.MemoryMB / alloc.MemoryMB) * 100.0)
	}
	if r.Prom != nil {
		if v, ok := r.Prom.Lookup(memPctMap, ip, node.Name); ok {
			memNowPct = v
		}
	}

	predCPU := scoring.ClampPct(cpuNow)
	predMem := scoring.ClampPct(memNowPct)
	spareCPU := scoring.Round2(100.0 - predCPU)
	spareMemMB := scoring.Round2(maxFloat(alloc.MemoryMB*(1.0-predMem/100.0), ramAvail))
	mode := "fallback"

	if r.ML != nil {
		pred, err := r.ML.Predict(clients.PredictRequest{
			NodeName:            node.Name,
			CPUNow:              cpuNow,
			CPU1mAgo:            cpu1m,
			CPU5mAvg:            cpu5m,
			RAMAvailMB:          ramAvail,
			MemoryNowPct:        memNowPct,
			Memory5mAvgPct:      memNowPct,
			AllocatableCPUCores: alloc.CPUCores,
			AllocatableMemoryMB: alloc.MemoryMB,
			PodCount:            len(podsOnNode),
			CorrelationID:       cid,
			Record:              true,
		}, cid)
		if err == nil && pred != nil && pred.Model != "fallback" {
			predCPU = scoring.ClampPct(pred.PredictedCPU5m)
			predMem = scoring.ClampPct(pred.PredictedMemory5m)
			spareCPU = pred.SpareCPUPct
			spareMemMB = pred.SpareMemoryMB
			mode = "ml"
		}
	}

	parts := scoring.ComputeWeightedScore(
		r.Cfg, pod, len(podsOnNode), spareCPU, spareMemMB, alloc.MemoryMB, predCPU, now,
	)

	return scoring.CandidateScore{
		NodeName:          node.Name,
		IP:                ip,
		CPUNow:            scoring.Round2(cpuNow),
		CPU1mAgo:          scoring.Round2(cpu1m),
		CPU5mAvg:          scoring.Round2(cpu5m),
		CPUSlope:          scoring.Round2(cpuNow - cpu1m),
		PredictedCPU5m:    scoring.Round2(predCPU),
		PredictedMemory5m: scoring.Round2(predMem),
		SpareCPUPct:       scoring.Round2(spareCPU),
		SpareMemoryMB:     scoring.Round2(spareMemMB),
		RAMAvailMB:        scoring.Round2(ramAvail),
		PodCount:          len(podsOnNode),
		SuitabilityScore:  parts.Total,
		ScoreParts:        parts,
		ScoringMode:       mode,
	}
}

func (r *Runner) publishDecision(rec DecisionRecord) {
	if r.Backend == nil {
		return
	}
	payload := map[string]any{
		"decision_id":    rec.DecisionID,
		"correlation_id": rec.CorrelationID,
		"created_at":     rec.CreatedAt,
		"pod_namespace":  rec.PodNamespace,
		"pod_name":       rec.PodName,
		"status":         rec.Status,
		"selected_node":  rec.SelectedNode,
		"winning_score":  rec.WinningScore,
		"scoring_mode":   rec.ScoringMode,
		"tie_break_rule": rec.TieBreakRule,
		"safety_verdict": rec.SafetyVerdict,
		"safety_reason":  rec.SafetyReason,
		"candidates":     rec.Candidates,
		"filtered_out":   rec.FilteredOut,
		"duration_ms":    rec.DurationMS,
	}
	if err := r.Backend.PostDecision(payload, rec.CorrelationID); err != nil {
		r.logJSON("warn", rec.CorrelationID, fmt.Sprintf("failed to persist decision %s: %v", rec.DecisionID, err))
	}
}

func (r *Runner) logJSON(level, cid, msg string) {
	if r.Logger == nil {
		return
	}
	entry := map[string]string{
		"ts":      time.Now().UTC().Format(time.RFC3339Nano),
		"level":   strings.ToUpper(level),
		"service": "scheduler",
		"message": msg,
	}
	if cid != "" {
		entry["correlation_id"] = cid
	}
	b, _ := json.Marshal(entry)
	r.Logger.Println(string(b))
}

func int64Ptr(v int64) *int64 { return &v }
func maxFloat(a, b float64) float64 {
	if a > b {
		return a
	}
	return b
}
