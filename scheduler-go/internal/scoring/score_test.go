package scoring

import (
	"testing"
	"time"

	corev1 "k8s.io/api/core/v1"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"

	"github.com/shaman177/kubespot/scheduler-go/internal/config"
)

func TestWeightedScoreFavorsMoreSpareCapacity(t *testing.T) {
	cfg := config.Load()
	pod := &corev1.Pod{
		ObjectMeta: metav1.ObjectMeta{
			Name:      "batch-1",
			Namespace: "default",
			Labels:    map[string]string{"kubespot.io/class": "batch", "kubespot.io/priority": "20"},
		},
	}
	now := time.Now().UTC()
	busy := ComputeWeightedScore(cfg, pod, 10, 20.0, 1024, 8192, 80.0, now)
	idle := ComputeWeightedScore(cfg, pod, 2, 85.0, 6144, 8192, 15.0, now)
	if idle.Total <= busy.Total {
		t.Fatalf("expected idle node score (%v) > busy node score (%v)", idle.Total, busy.Total)
	}
}

func TestTieBreakPrefersLeastRecentlySelected(t *testing.T) {
	now := time.Now().UTC()
	c := []CandidateScore{
		{NodeName: "worker-1", SuitabilityScore: 75.0, PodCount: 2},
		{NodeName: "worker-2", SuitabilityScore: 75.02, PodCount: 2},
	}
	last := map[string]time.Time{
		"worker-1": now.Add(-2 * time.Minute),
		"worker-2": now.Add(-10 * time.Second),
	}
	best, info := ChooseBestNode(c, last)
	if best == nil || best.NodeName != "worker-1" {
		t.Fatalf("expected worker-1 to win tie-break, got %+v", best)
	}
	if info.Rule != "least_recently_selected_then_fewest_pods" {
		t.Fatalf("unexpected tie-break rule: %s", info.Rule)
	}
}
