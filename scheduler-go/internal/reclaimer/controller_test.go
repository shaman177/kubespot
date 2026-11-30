package reclaimer

import (
	"context"
	"encoding/json"
	"io"
	"log"
	"net/http"
	"net/http/httptest"
	"sync"
	"testing"
	"time"

	corev1 "k8s.io/api/core/v1"
	"k8s.io/apimachinery/pkg/api/resource"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"k8s.io/client-go/kubernetes/fake"

	"github.com/shaman177/kubespot/scheduler-go/internal/clients"
	"github.com/shaman177/kubespot/scheduler-go/internal/config"
)

func podWithMeta(ns, name, node, cpu, mem string, labels map[string]string) *corev1.Pod {
	phase := corev1.PodRunning
	if node == "" {
		phase = corev1.PodPending
	}
	return &corev1.Pod{
		ObjectMeta: metav1.ObjectMeta{Name: name, Namespace: ns, Labels: labels},
		Spec: corev1.PodSpec{
			SchedulerName: "kubespot",
			NodeName:      node,
			Containers: []corev1.Container{
				{
					Name: "app",
					Resources: corev1.ResourceRequirements{
						Requests: corev1.ResourceList{
							corev1.ResourceCPU:    resource.MustParse(cpu),
							corev1.ResourceMemory: resource.MustParse(mem),
						},
					},
				},
			},
		},
		Status: corev1.PodStatus{Phase: phase},
	}
}

func TestRankVictimsPrefersCheckpointableAndLowestPriority(t *testing.T) {
	pods := []*corev1.Pod{
		podWithMeta("kube-system", "coredns", "worker-1", "100m", "128Mi", map[string]string{"kubespot.io/class": "batch"}),
		podWithMeta("default", "prod-api", "worker-1", "1", "512Mi", map[string]string{"kubespot.io/class": "critical", "kubespot.io/priority": "100"}),
		podWithMeta("default", "batch-high", "worker-1", "1", "512Mi", map[string]string{"kubespot.io/class": "batch", "kubespot.io/priority": "30", "kubespot.io/interruptible": "true"}),
		podWithMeta("default", "batch-ckpt", "worker-1", "1", "512Mi", map[string]string{"kubespot.io/class": "batch", "kubespot.io/priority": "20", "kubespot.io/interruptible": "true", "kubespot.io/checkpointable": "true"}),
		podWithMeta("default", "batch-locked", "worker-1", "1", "512Mi", map[string]string{"kubespot.io/class": "batch", "kubespot.io/priority": "5", "kubespot.io/interruptible": "false"}),
	}
	ranked := RankVictims(pods)
	if len(ranked) != 2 {
		t.Fatalf("expected 2 eligible victims, got %d", len(ranked))
	}
	if ranked[0].Name != "batch-ckpt" {
		t.Fatalf("expected checkpointable pod first, got %s", ranked[0].Name)
	}
	if ranked[1].Name != "batch-high" {
		t.Fatalf("expected batch-high second, got %s", ranked[1].Name)
	}
}

func TestReclaimEndToEndEvictsAndVerifiesRelease(t *testing.T) {
	node := &corev1.Node{
		ObjectMeta: metav1.ObjectMeta{Name: "worker-1"},
		Status: corev1.NodeStatus{
			Conditions: []corev1.NodeCondition{{Type: corev1.NodeReady, Status: corev1.ConditionTrue}},
			Allocatable: corev1.ResourceList{
				corev1.ResourceCPU:    resource.MustParse("4"),
				corev1.ResourceMemory: resource.MustParse("8Gi"),
			},
		},
	}
	batchVictim := podWithMeta("default", "batch-1", "worker-1", "3", "2Gi", map[string]string{
		"kubespot.io/class":          "batch",
		"kubespot.io/priority":       "10",
		"kubespot.io/interruptible":  "true",
		"kubespot.io/checkpointable": "true",
	})
	criticalPending := podWithMeta("default", "prod-urgent", "", "2", "1Gi", map[string]string{
		"kubespot.io/class":    "critical",
		"kubespot.io/priority": "100",
	})

	kube := fake.NewSimpleClientset(node, batchVictim, criticalPending)

	safetySrv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		_ = json.NewEncoder(w).Encode(clients.ValidateResponse{
			Verdict:    "approved",
			ReasonCode: "approved",
			Message:    "approved",
		})
	}))
	defer safetySrv.Close()

	var mu sync.Mutex
	var statuses []string
	backendSrv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var body map[string]any
		_ = json.NewDecoder(r.Body).Decode(&body)
		mu.Lock()
		if s, ok := body["status"].(string); ok {
			statuses = append(statuses, s)
		}
		mu.Unlock()
		_ = json.NewEncoder(w).Encode(map[string]any{"status": body["status"]})
	}))
	defer backendSrv.Close()

	cfg := config.Load()
	cfg.SafetyURL = safetySrv.URL
	cfg.BackendURL = backendSrv.URL
	cfg.ReclaimVerifyTimeout = 5 * time.Second

	_, safety, backend, _ := clients.NewFromConfig(cfg)
	ctrl := NewController(cfg, kube, safety, backend, log.New(io.Discard, "", 0))
	ctrl.PollStep = 20 * time.Millisecond

	var evicted []string
	ctrl.EvictFunc = func(ctx context.Context, pod *corev1.Pod) error {
		evicted = append(evicted, pod.Namespace+"/"+pod.Name)
		return kube.CoreV1().Pods(pod.Namespace).Delete(ctx, pod.Name, metav1.DeleteOptions{})
	}

	count, err := ctrl.ReconcileOnce(context.Background())
	if err != nil {
		t.Fatalf("ReconcileOnce error: %v", err)
	}
	if count != 1 || len(evicted) != 1 || evicted[0] != "default/batch-1" {
		t.Fatalf("expected 1 eviction of default/batch-1, got count=%d evicted=%v", count, evicted)
	}
	if len(statuses) == 0 || statuses[len(statuses)-1] != "executed" {
		t.Fatalf("expected final action status 'executed', got %v", statuses)
	}
}
