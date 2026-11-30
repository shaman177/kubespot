package placement

import (
	"strings"
	"testing"

	corev1 "k8s.io/api/core/v1"
	"k8s.io/apimachinery/pkg/api/resource"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
)

func makeNode(name string) *corev1.Node {
	return &corev1.Node{
		ObjectMeta: metav1.ObjectMeta{
			Name:   name,
			Labels: map[string]string{"zone": "a"},
		},
		Status: corev1.NodeStatus{
			Conditions: []corev1.NodeCondition{
				{Type: corev1.NodeReady, Status: corev1.ConditionTrue},
			},
			Allocatable: corev1.ResourceList{
				corev1.ResourceCPU:    resource.MustParse("4"),
				corev1.ResourceMemory: resource.MustParse("8Gi"),
			},
		},
	}
}

func makePod(name, cpu, mem string) *corev1.Pod {
	return &corev1.Pod{
		ObjectMeta: metav1.ObjectMeta{Name: name, Namespace: "default"},
		Spec: corev1.PodSpec{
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
	}
}

func TestReadyNodeAcceptsSmallPod(t *testing.T) {
	if reason := NodeFilterReason(makeNode("worker-1"), makePod("demo", "100m", "128Mi"), nil); reason != "" {
		t.Fatalf("expected node to accept pod, got %q", reason)
	}
}

func TestUnschedulableAndNotReadyRejected(t *testing.T) {
	n := makeNode("worker-1")
	n.Spec.Unschedulable = true
	if r := NodeFilterReason(n, makePod("demo", "100m", "128Mi"), nil); !strings.Contains(r, "unschedulable") {
		t.Fatalf("expected unschedulable rejection, got %q", r)
	}

	n2 := makeNode("worker-2")
	n2.Status.Conditions[0].Status = corev1.ConditionFalse
	if r := NodeFilterReason(n2, makePod("demo", "100m", "128Mi"), nil); !strings.Contains(r, "not Ready") {
		t.Fatalf("expected not Ready rejection, got %q", r)
	}
}

func TestUntoleratedTaintRejected(t *testing.T) {
	n := makeNode("worker-1")
	n.Spec.Taints = []corev1.Taint{{Key: "dedicated", Value: "gpu", Effect: corev1.TaintEffectNoSchedule}}
	p := makePod("demo", "100m", "128Mi")
	if r := NodeFilterReason(n, p, nil); !strings.Contains(r, "untolerated taint") {
		t.Fatalf("expected taint rejection, got %q", r)
	}
	p.Spec.Tolerations = []corev1.Toleration{{Key: "dedicated", Operator: corev1.TolerationOpExists}}
	if r := NodeFilterReason(n, p, nil); r != "" {
		t.Fatalf("expected tolerated taint to pass, got %q", r)
	}
}

func TestNodeSelectorAndAffinity(t *testing.T) {
	n := makeNode("worker-1")
	p := makePod("demo", "100m", "128Mi")
	p.Spec.NodeSelector = map[string]string{"zone": "b"}
	if r := NodeFilterReason(n, p, nil); !strings.Contains(r, "nodeSelector") {
		t.Fatalf("expected nodeSelector mismatch, got %q", r)
	}

	p.Spec.NodeSelector = nil
	p.Spec.Affinity = &corev1.Affinity{
		NodeAffinity: &corev1.NodeAffinity{
			RequiredDuringSchedulingIgnoredDuringExecution: &corev1.NodeSelector{
				NodeSelectorTerms: []corev1.NodeSelectorTerm{
					{
						MatchExpressions: []corev1.NodeSelectorRequirement{
							{Key: "zone", Operator: corev1.NodeSelectorOpIn, Values: []string{"b"}},
						},
					},
				},
			},
		},
	}
	if r := NodeFilterReason(n, p, nil); !strings.Contains(r, "affinity") {
		t.Fatalf("expected affinity mismatch, got %q", r)
	}
}

func TestOversizedPodCapacityRejected(t *testing.T) {
	n := makeNode("worker-1")
	existing := makePod("existing", "3800m", "6Gi")
	oversized := makePod("huge", "500m", "128Mi")
	if r := NodeFilterReason(n, oversized, []*corev1.Pod{existing}); !strings.Contains(r, "insufficient CPU") {
		t.Fatalf("expected insufficient CPU rejection, got %q", r)
	}
}
