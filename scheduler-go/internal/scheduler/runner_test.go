package scheduler

import (
	"context"
	"encoding/json"
	"io"
	"log"
	"net/http"
	"net/http/httptest"
	"sync"
	"testing"

	corev1 "k8s.io/api/core/v1"
	"k8s.io/apimachinery/pkg/api/resource"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"k8s.io/client-go/kubernetes/fake"

	"github.com/shaman177/kubespot/scheduler-go/internal/clients"
	"github.com/shaman177/kubespot/scheduler-go/internal/config"
)

func testPod(name, cpu, mem string) *corev1.Pod {
	return &corev1.Pod{
		ObjectMeta: metav1.ObjectMeta{
			Name:      name,
			Namespace: "default",
			Labels:    map[string]string{"kubespot.io/class": "batch", "kubespot.io/priority": "20"},
		},
		Spec: corev1.PodSpec{
			SchedulerName: "kubespot",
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
		Status: corev1.PodStatus{Phase: corev1.PodPending},
	}
}

func TestParityThreePodsBoundAndOversizedRejected(t *testing.T) {
	kube := fake.NewSimpleClientset(
		&corev1.Node{
			ObjectMeta: metav1.ObjectMeta{Name: "control-plane", Labels: map[string]string{"node-role.kubernetes.io/control-plane": ""}},
			Spec:       corev1.NodeSpec{Taints: []corev1.Taint{{Key: "node-role.kubernetes.io/control-plane", Effect: corev1.TaintEffectNoSchedule}}},
			Status: corev1.NodeStatus{
				Addresses:   []corev1.NodeAddress{{Type: corev1.NodeInternalIP, Address: "172.18.0.1"}},
				Conditions:  []corev1.NodeCondition{{Type: corev1.NodeReady, Status: corev1.ConditionTrue}},
				Allocatable: corev1.ResourceList{corev1.ResourceCPU: resource.MustParse("4"), corev1.ResourceMemory: resource.MustParse("8Gi")},
			},
		},
		&corev1.Node{
			ObjectMeta: metav1.ObjectMeta{Name: "worker-1", Labels: map[string]string{"node-role.kubernetes.io/worker": ""}},
			Status: corev1.NodeStatus{
				Addresses:   []corev1.NodeAddress{{Type: corev1.NodeInternalIP, Address: "172.18.0.2"}},
				Conditions:  []corev1.NodeCondition{{Type: corev1.NodeReady, Status: corev1.ConditionTrue}},
				Allocatable: corev1.ResourceList{corev1.ResourceCPU: resource.MustParse("4"), corev1.ResourceMemory: resource.MustParse("8Gi")},
			},
		},
		&corev1.Node{
			ObjectMeta: metav1.ObjectMeta{Name: "worker-2", Labels: map[string]string{"node-role.kubernetes.io/worker": ""}},
			Status: corev1.NodeStatus{
				Addresses:   []corev1.NodeAddress{{Type: corev1.NodeInternalIP, Address: "172.18.0.3"}},
				Conditions:  []corev1.NodeCondition{{Type: corev1.NodeReady, Status: corev1.ConditionTrue}},
				Allocatable: corev1.ResourceList{corev1.ResourceCPU: resource.MustParse("4"), corev1.ResourceMemory: resource.MustParse("8Gi")},
			},
		},
		testPod("demo-1", "100m", "128Mi"),
		testPod("demo-2", "100m", "128Mi"),
		testPod("demo-3", "100m", "128Mi"),
		testPod("oversized", "64", "128Mi"),
	)

	mlSrv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var req clients.PredictRequest
		_ = json.NewDecoder(r.Body).Decode(&req)
		pred := 25.0
		if req.NodeName == "worker-2" {
			pred = 15.0
		}
		_ = json.NewEncoder(w).Encode(clients.PredictResponse{
			NodeName:          req.NodeName,
			Model:             "xgboost",
			ModelVersion:      "xgboost-v2",
			Source:            "real",
			PredictedCPU5m:    pred,
			PredictedMemory5m: 30.0,
			SpareCPUPct:       100.0 - pred,
			SpareMemoryMB:     5500.0,
		})
	}))
	defer mlSrv.Close()

	safetySrv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		_ = json.NewEncoder(w).Encode(clients.ValidateResponse{
			Verdict:    "approved",
			ReasonCode: "approved",
			Message:    "approved",
		})
	}))
	defer safetySrv.Close()

	var mu sync.Mutex
	var recorded []map[string]any
	backendSrv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		body, _ := io.ReadAll(r.Body)
		var item map[string]any
		_ = json.Unmarshal(body, &item)
		mu.Lock()
		recorded = append(recorded, item)
		mu.Unlock()
		_ = json.NewEncoder(w).Encode(map[string]any{"decision_id": item["decision_id"]})
	}))
	defer backendSrv.Close()

	cfg := config.Load()
	cfg.MLServiceURL = mlSrv.URL
	cfg.SafetyURL = safetySrv.URL
	cfg.BackendURL = backendSrv.URL

	ml, safety, backend, prom := clients.NewFromConfig(cfg)
	runner := NewRunner(cfg, kube, ml, safety, backend, prom, log.New(io.Discard, "", 0))

	bound := map[string]string{}
	runner.Binder = func(_ context.Context, pod *corev1.Pod, nodeName string) error {
		bound[pod.Name] = nodeName
		return nil
	}

	records, err := runner.ScheduleOnce(context.Background())
	if err != nil {
		t.Fatalf("ScheduleOnce error: %v", err)
	}
	if len(records) != 4 {
		t.Fatalf("expected 4 decision records, got %d", len(records))
	}

	scheduledCount := 0
	unschedCount := 0
	for _, rec := range records {
		switch rec.Status {
		case "scheduled":
			scheduledCount++
			if rec.ScoringMode != "ml" {
				t.Fatalf("expected scoring_mode=ml, got %s", rec.ScoringMode)
			}
		case "unschedulable":
			unschedCount++
			if rec.PodName != "oversized" {
				t.Fatalf("unexpected unschedulable pod %s", rec.PodName)
			}
		}
	}
	if scheduledCount != 3 || unschedCount != 1 {
		t.Fatalf("expected 3 scheduled and 1 unschedulable, got %d scheduled, %d unschedulable", scheduledCount, unschedCount)
	}
	if len(bound) != 3 {
		t.Fatalf("expected 3 bound pods, got %d", len(bound))
	}
	if len(recorded) != 4 {
		t.Fatalf("expected 4 decisions posted to backend, got %d", len(recorded))
	}
}

func TestFallbackWhenMLDownAndSafetyRejectionBlocksBind(t *testing.T) {
	kube := fake.NewSimpleClientset(
		&corev1.Node{
			ObjectMeta: metav1.ObjectMeta{Name: "worker-1", Labels: map[string]string{"node-role.kubernetes.io/worker": ""}},
			Status: corev1.NodeStatus{
				Addresses:   []corev1.NodeAddress{{Type: corev1.NodeInternalIP, Address: "172.18.0.2"}},
				Conditions:  []corev1.NodeCondition{{Type: corev1.NodeReady, Status: corev1.ConditionTrue}},
				Allocatable: corev1.ResourceList{corev1.ResourceCPU: resource.MustParse("4"), corev1.ResourceMemory: resource.MustParse("8Gi")},
			},
		},
		testPod("demo-fallback", "100m", "128Mi"),
	)

	// Safety rejects
	safetySrv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		_ = json.NewEncoder(w).Encode(clients.ValidateResponse{
			Verdict:    "rejected",
			ReasonCode: "reservation_breach",
			Message:    "would breach CPU reserve",
		})
	}))
	defer safetySrv.Close()

	cfg := config.Load()
	cfg.MLServiceURL = "http://127.0.0.1:1" // unreachable
	cfg.SafetyURL = safetySrv.URL
	cfg.BackendURL = ""

	ml, safety, _, _ := clients.NewFromConfig(cfg)
	runner := NewRunner(cfg, kube, ml, safety, nil, nil, log.New(io.Discard, "", 0))

	boundCalled := false
	runner.Binder = func(_ context.Context, _ *corev1.Pod, _ string) error {
		boundCalled = true
		return nil
	}

	records, err := runner.ScheduleOnce(context.Background())
	if err != nil {
		t.Fatalf("ScheduleOnce error: %v", err)
	}
	if len(records) != 1 {
		t.Fatalf("expected 1 record, got %d", len(records))
	}
	if records[0].ScoringMode != "fallback" {
		t.Fatalf("expected fallback scoring_mode when ML down, got %s", records[0].ScoringMode)
	}
	if records[0].Status != "rejected" || records[0].SafetyVerdict != "rejected" {
		t.Fatalf("expected safety rejection, got status=%s verdict=%s", records[0].Status, records[0].SafetyVerdict)
	}
	if boundCalled {
		t.Fatalf("Binder must NOT be called when Safety rejects")
	}
}
