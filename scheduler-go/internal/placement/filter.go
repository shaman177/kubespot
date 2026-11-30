package placement

import (
	"fmt"
	"strconv"
	"strings"

	corev1 "k8s.io/api/core/v1"
)

// Resources holds parsed CPU (cores) and Memory (MiB).
type Resources struct {
	CPUCores float64
	MemoryMB float64
}

// NodeIsReady returns true iff the node has Ready=True condition.
func NodeIsReady(node *corev1.Node) bool {
	for _, cond := range node.Status.Conditions {
		if cond.Type == corev1.NodeReady {
			return cond.Status == corev1.ConditionTrue
		}
	}
	return false
}

// NodeRoles extracts node-role.kubernetes.io/* roles from labels.
func NodeRoles(node *corev1.Node) []string {
	roles := make([]string, 0)
	for k := range node.Labels {
		if strings.HasPrefix(k, "node-role.kubernetes.io/") {
			roles = append(roles, strings.TrimPrefix(k, "node-role.kubernetes.io/"))
		}
	}
	return roles
}

// NodeInternalIP returns the InternalIP address of a node if advertised.
func NodeInternalIP(node *corev1.Node) string {
	for _, addr := range node.Status.Addresses {
		if addr.Type == corev1.NodeInternalIP {
			return addr.Address
		}
	}
	return ""
}

// ToleratesTaint mirrors Kubernetes taint/toleration matching.
func ToleratesTaint(tol corev1.Toleration, taint corev1.Taint) bool {
	if tol.Effect != "" && taint.Effect != "" && tol.Effect != taint.Effect {
		return false
	}
	if tol.Operator == corev1.TolerationOpExists {
		return tol.Key == "" || tol.Key == taint.Key
	}
	return tol.Key == taint.Key && tol.Value == taint.Value
}

// UntoleratedTaints returns NoSchedule/NoExecute taints not tolerated by pod.
func UntoleratedTaints(node *corev1.Node, pod *corev1.Pod) []corev1.Taint {
	var blocking []corev1.Taint
	for _, taint := range node.Spec.Taints {
		if taint.Effect != corev1.TaintEffectNoSchedule && taint.Effect != corev1.TaintEffectNoExecute {
			continue
		}
		tolerated := false
		for _, tol := range pod.Spec.Tolerations {
			if ToleratesTaint(tol, taint) {
				tolerated = true
				break
			}
		}
		if !tolerated {
			blocking = append(blocking, taint)
		}
	}
	return blocking
}

func matchesNodeSelector(node *corev1.Node, pod *corev1.Pod) bool {
	for k, v := range pod.Spec.NodeSelector {
		if node.Labels == nil || node.Labels[k] != v {
			return false
		}
	}
	return true
}

func matchRequirement(val string, present bool, op corev1.NodeSelectorOperator, values []string) bool {
	inValues := func() bool {
		for _, candidate := range values {
			if candidate == val {
				return true
			}
		}
		return false
	}
	switch op {
	case corev1.NodeSelectorOpIn:
		return present && inValues()
	case corev1.NodeSelectorOpNotIn:
		return !inValues()
	case corev1.NodeSelectorOpExists:
		return present
	case corev1.NodeSelectorOpDoesNotExist:
		return !present
	case corev1.NodeSelectorOpGt, corev1.NodeSelectorOpLt:
		if !present || len(values) == 0 {
			return false
		}
		left, err1 := strconv.Atoi(val)
		right, err2 := strconv.Atoi(values[0])
		if err1 != nil || err2 != nil {
			return false
		}
		if op == corev1.NodeSelectorOpGt {
			return left > right
		}
		return left < right
	default:
		return false
	}
}

func matchesNodeAffinity(node *corev1.Node, pod *corev1.Pod) bool {
	if pod.Spec.Affinity == nil || pod.Spec.Affinity.NodeAffinity == nil {
		return true
	}
	req := pod.Spec.Affinity.NodeAffinity.RequiredDuringSchedulingIgnoredDuringExecution
	if req == nil || len(req.NodeSelectorTerms) == 0 {
		return true
	}
	for _, term := range req.NodeSelectorTerms {
		allExprs := true
		for _, expr := range term.MatchExpressions {
			val, ok := node.Labels[expr.Key]
			if !matchRequirement(val, ok, expr.Operator, expr.Values) {
				allExprs = false
				break
			}
		}
		if !allExprs {
			continue
		}
		allFields := true
		for _, field := range term.MatchFields {
			var val string
			var ok bool
			if field.Key == "metadata.name" {
				val, ok = node.Name, true
			}
			if !matchRequirement(val, ok, field.Operator, field.Values) {
				allFields = false
				break
			}
		}
		if allFields {
			return true
		}
	}
	return false
}

// RequestedResources computes effective pod CPU (cores) and Memory (MiB).
func RequestedResources(pod *corev1.Pod) Resources {
	var total Resources
	for _, c := range pod.Spec.Containers {
		if c.Resources.Requests != nil {
			if q, ok := c.Resources.Requests[corev1.ResourceCPU]; ok {
				total.CPUCores += float64(q.MilliValue()) / 1000.0
			}
			if q, ok := c.Resources.Requests[corev1.ResourceMemory]; ok {
				total.MemoryMB += float64(q.Value()) / (1024.0 * 1024.0)
			}
		}
	}
	var initMax Resources
	for _, c := range pod.Spec.InitContainers {
		if c.Resources.Requests != nil {
			if q, ok := c.Resources.Requests[corev1.ResourceCPU]; ok {
				cpu := float64(q.MilliValue()) / 1000.0
				if cpu > initMax.CPUCores {
					initMax.CPUCores = cpu
				}
			}
			if q, ok := c.Resources.Requests[corev1.ResourceMemory]; ok {
				mem := float64(q.Value()) / (1024.0 * 1024.0)
				if mem > initMax.MemoryMB {
					initMax.MemoryMB = mem
				}
			}
		}
	}
	if initMax.CPUCores > total.CPUCores {
		total.CPUCores = initMax.CPUCores
	}
	if initMax.MemoryMB > total.MemoryMB {
		total.MemoryMB = initMax.MemoryMB
	}
	if pod.Spec.Overhead != nil {
		if q, ok := pod.Spec.Overhead[corev1.ResourceCPU]; ok {
			total.CPUCores += float64(q.MilliValue()) / 1000.0
		}
		if q, ok := pod.Spec.Overhead[corev1.ResourceMemory]; ok {
			total.MemoryMB += float64(q.Value()) / (1024.0 * 1024.0)
		}
	}
	return total
}

// AllocatableResources returns node allocatable CPU (cores) and Memory (MiB).
func AllocatableResources(node *corev1.Node) Resources {
	var res Resources
	if q, ok := node.Status.Allocatable[corev1.ResourceCPU]; ok {
		res.CPUCores = float64(q.MilliValue()) / 1000.0
	}
	if q, ok := node.Status.Allocatable[corev1.ResourceMemory]; ok {
		res.MemoryMB = float64(q.Value()) / (1024.0 * 1024.0)
	}
	return res
}

// UsedResources sums active pod resource requests on a node.
func UsedResources(pods []*corev1.Pod) Resources {
	var used Resources
	for _, p := range pods {
		if p.Status.Phase == corev1.PodSucceeded || p.Status.Phase == corev1.PodFailed {
			continue
		}
		r := RequestedResources(p)
		used.CPUCores += r.CPUCores
		used.MemoryMB += r.MemoryMB
	}
	return used
}

// CapacityReason checks whether a node has enough allocatable CPU and memory.
func CapacityReason(node *corev1.Node, pod *corev1.Pod, podsOnNode []*corev1.Pod) string {
	alloc := AllocatableResources(node)
	used := UsedResources(podsOnNode)
	req := RequestedResources(pod)

	if alloc.CPUCores > 0 && used.CPUCores+req.CPUCores > alloc.CPUCores+1e-9 {
		return fmt.Sprintf("insufficient CPU (%.3f > %.3f cores)", used.CPUCores+req.CPUCores, alloc.CPUCores)
	}
	if alloc.MemoryMB > 0 && used.MemoryMB+req.MemoryMB > alloc.MemoryMB+1e-6 {
		return fmt.Sprintf("insufficient memory (%.0fMi > %.0fMi)", used.MemoryMB+req.MemoryMB, alloc.MemoryMB)
	}
	return ""
}

// NodeFilterReason returns an empty string if node can host pod, or the rejection reason.
func NodeFilterReason(node *corev1.Node, pod *corev1.Pod, podsOnNode []*corev1.Pod) string {
	if node.Spec.Unschedulable {
		return "node is marked unschedulable"
	}
	if !NodeIsReady(node) {
		return "node is not Ready"
	}
	if blocking := UntoleratedTaints(node, pod); len(blocking) > 0 {
		parts := make([]string, 0, len(blocking))
		for _, t := range blocking {
			parts = append(parts, fmt.Sprintf("%s=%s:%s", t.Key, t.Value, t.Effect))
		}
		return fmt.Sprintf("untolerated taint (%s)", strings.Join(parts, ", "))
	}
	if !matchesNodeSelector(node, pod) {
		return "nodeSelector does not match"
	}
	if !matchesNodeAffinity(node, pod) {
		return "required node affinity does not match"
	}
	return CapacityReason(node, pod, podsOnNode)
}
