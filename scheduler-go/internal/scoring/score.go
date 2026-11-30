package scoring

import (
	"math"
	"sort"
	"strconv"
	"strings"
	"time"

	corev1 "k8s.io/api/core/v1"

	"github.com/shaman177/kubespot/scheduler-go/internal/config"
)

const ScoreEpsilon = 0.05

// ScoreBreakdown captures every component of the weighted scoring formula.
type ScoreBreakdown struct {
	Priority         float64 `json:"priority"`
	Deadline         float64 `json:"deadline"`
	Fairness         float64 `json:"fairness"`
	Efficiency       float64 `json:"efficiency"`
	InterruptionCost float64 `json:"interruption_cost"`
	Total            float64 `json:"total"`
}

// CandidateScore holds node metrics, forecast, and score details for decision logging.
type CandidateScore struct {
	NodeName          string         `json:"node_name"`
	IP                string         `json:"ip"`
	CPUNow            float64        `json:"cpu_now"`
	CPU1mAgo          float64        `json:"cpu_1m_ago"`
	CPU5mAvg          float64        `json:"cpu_5m_avg"`
	CPUSlope          float64        `json:"cpu_slope"`
	PredictedCPU5m    float64        `json:"predicted_cpu_5m"`
	PredictedMemory5m float64        `json:"predicted_memory_5m"`
	SpareCPUPct       float64        `json:"spare_cpu_pct"`
	SpareMemoryMB     float64        `json:"spare_memory_mb"`
	RAMAvailMB        float64        `json:"ram_avail_mb"`
	PodCount          int            `json:"pod_count"`
	SuitabilityScore  float64        `json:"suitability_score"`
	ScoreParts        ScoreBreakdown `json:"score_parts"`
	ScoringMode       string         `json:"scoring_mode"` // "ml" or "fallback"
}

// TieBreakInfo describes how the winner was selected among top candidates.
type TieBreakInfo struct {
	Rule      string   `json:"rule"`
	TiedNodes []string `json:"tied_nodes"`
}

// ClampPct bounds percentages to [0, 100].
func ClampPct(v float64) float64 {
	if v < 0 {
		return 0
	}
	if v > 100 {
		return 100
	}
	return v
}

func Round2(v float64) float64 {
	return math.Round(v*100) / 100
}

// PodPriority extracts normalized 0..100 priority from kubespot.io/priority or class.
func PodPriority(pod *corev1.Pod) float64 {
	raw := podMetaValue(pod, "kubespot.io/priority")
	if raw != "" {
		if p, err := strconv.ParseFloat(raw, 64); err == nil {
			return ClampPct(p)
		}
	}
	if strings.EqualFold(podMetaValue(pod, "kubespot.io/class"), "critical") {
		return 100.0
	}
	return 20.0
}

// PodDeadlineUrgency maps deadline proximity to 0..100 (higher = tighter deadline).
func PodDeadlineUrgency(pod *corev1.Pod, now time.Time) float64 {
	raw := podMetaValue(pod, "kubespot.io/deadline")
	if raw == "" {
		return 40.0
	}
	var remainingSec float64
	if secs, err := strconv.ParseFloat(raw, 64); err == nil {
		remainingSec = secs
	} else if dt, err := time.Parse(time.RFC3339, raw); err == nil {
		remainingSec = dt.Sub(now).Seconds()
	} else {
		return 40.0
	}
	if remainingSec <= 0 {
		return 100.0
	}
	// 0s -> 100, 3600s+ -> 10
	urgency := 100.0 - (remainingSec/3600.0)*90.0
	if urgency < 10.0 {
		return 10.0
	}
	return ClampPct(urgency)
}

// InterruptionRisk estimates interruption penalty (0..100) on a candidate node.
func InterruptionRisk(pod *corev1.Pod, predictedCPU5m float64) float64 {
	class := strings.ToLower(podMetaValue(pod, "kubespot.io/class"))
	checkpointable := strings.EqualFold(podMetaValue(pod, "kubespot.io/checkpointable"), "true")
	if class == "critical" {
		return 0.0
	}
	base := ClampPct(predictedCPU5m) * 0.5
	if checkpointable {
		base *= 0.4
	}
	return Round2(base)
}

// ComputeWeightedScore evaluates:
// Score = w1*Priority + w2*Deadline + w3*Fairness + w4*Efficiency - w5*InterruptionCost
func ComputeWeightedScore(
	cfg config.Settings,
	pod *corev1.Pod,
	podCount int,
	spareCPUPct float64,
	spareMemoryMB float64,
	allocatableMemoryMB float64,
	predictedCPU5m float64,
	now time.Time,
) ScoreBreakdown {
	prio := PodPriority(pod)
	deadline := PodDeadlineUrgency(pod, now)
	fairness := math.Max(0.0, 100.0-float64(podCount)*4.0)

	memSparePct := 50.0
	if allocatableMemoryMB > 0 {
		memSparePct = ClampPct((spareMemoryMB / allocatableMemoryMB) * 100.0)
	}
	efficiency := 0.7*ClampPct(spareCPUPct) + 0.3*memSparePct
	interruption := InterruptionRisk(pod, predictedCPU5m)

	total := cfg.WeightPriority*prio +
		cfg.WeightDeadline*deadline +
		cfg.WeightFairness*fairness +
		cfg.WeightEfficiency*efficiency -
		cfg.WeightInterruption*interruption

	return ScoreBreakdown{
		Priority:         Round2(prio),
		Deadline:         Round2(deadline),
		Fairness:         Round2(fairness),
		Efficiency:       Round2(efficiency),
		InterruptionCost: Round2(interruption),
		Total:            Round2(total),
	}
}

// ChooseBestNode selects the highest-scoring candidate and breaks ties deterministically:
// least recently selected -> fewest pods -> lexicographically smallest node name.
func ChooseBestNode(candidates []CandidateScore, lastSelected map[string]time.Time) (*CandidateScore, TieBreakInfo) {
	if len(candidates) == 0 {
		return nil, TieBreakInfo{Rule: "no_candidates", TiedNodes: []string{}}
	}

	topScore := candidates[0].SuitabilityScore
	for _, c := range candidates[1:] {
		if c.SuitabilityScore > topScore {
			topScore = c.SuitabilityScore
		}
	}

	tied := make([]CandidateScore, 0, len(candidates))
	for _, c := range candidates {
		if math.Abs(c.SuitabilityScore-topScore) <= ScoreEpsilon {
			tied = append(tied, c)
		}
	}

	if len(tied) == 1 {
		chosen := tied[0]
		return &chosen, TieBreakInfo{Rule: "highest_score", TiedNodes: []string{chosen.NodeName}}
	}

	sort.Slice(tied, func(i, j int) bool {
		ti, oki := lastSelected[tied[i].NodeName]
		tj, okj := lastSelected[tied[j].NodeName]
		if !oki && okj {
			return true
		}
		if oki && !okj {
			return false
		}
		if oki && okj && !ti.Equal(tj) {
			return ti.Before(tj)
		}
		if tied[i].PodCount != tied[j].PodCount {
			return tied[i].PodCount < tied[j].PodCount
		}
		return tied[i].NodeName < tied[j].NodeName
	})

	names := make([]string, len(tied))
	for i, c := range tied {
		names[i] = c.NodeName
	}
	chosen := tied[0]
	return &chosen, TieBreakInfo{
		Rule:      "least_recently_selected_then_fewest_pods",
		TiedNodes: names,
	}
}

func podMetaValue(pod *corev1.Pod, key string) string {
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
