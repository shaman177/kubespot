package config

import (
	"os"
	"strconv"
	"strings"
	"time"
)

// Settings holds single-source configuration for Go scheduler and reclaimer binaries.
type Settings struct {
	SchedulerName         string
	BackendURL            string
	InternalToken         string
	MLServiceURL          string
	SafetyURL             string
	PrometheusURL         string
	NodeExporterPort      int
	HTTPTimeout           time.Duration
	DryRun                bool
	MetricsAddr           string
	WeightPriority        float64
	WeightDeadline        float64
	WeightFairness        float64
	WeightEfficiency      float64
	WeightInterruption    float64
	ReclaimPollInterval   time.Duration
	ReclaimVerifyTimeout  time.Duration
}

// Load reads settings from environment variables with safe defaults.
func Load() Settings {
	return Settings{
		SchedulerName:        env("KUBESPOT_SCHEDULER_NAME", "kubespot"),
		BackendURL:           strings.TrimRight(env("KUBESPOT_BACKEND_URL", "http://localhost:8080"), "/"),
		InternalToken:        env("KUBESPOT_INTERNAL_TOKEN", "kubespot-internal-dev-token"),
		MLServiceURL:         strings.TrimRight(env("KUBESPOT_ML_SERVICE_URL", "http://localhost:8000"), "/"),
		SafetyURL:            strings.TrimRight(env("KUBESPOT_SAFETY_URL", "http://localhost:8003"), "/"),
		PrometheusURL:        env("KUBESPOT_PROMETHEUS_URL", "http://localhost:9090/api/v1/query"),
		NodeExporterPort:     envInt("KUBESPOT_NODE_EXPORTER_PORT", 9100),
		HTTPTimeout:          time.Duration(envFloat("KUBESPOT_HTTP_TIMEOUT", 5.0) * float64(time.Second)),
		DryRun:               envBool("KUBESPOT_DRY_RUN", false),
		MetricsAddr:          env("KUBESPOT_GO_METRICS_ADDR", ":8090"),
		WeightPriority:       envFloat("KUBESPOT_WEIGHT_PRIORITY", 0.30),
		WeightDeadline:       envFloat("KUBESPOT_WEIGHT_DEADLINE", 0.20),
		WeightFairness:       envFloat("KUBESPOT_WEIGHT_FAIRNESS", 0.15),
		WeightEfficiency:     envFloat("KUBESPOT_WEIGHT_EFFICIENCY", 0.25),
		WeightInterruption:   envFloat("KUBESPOT_WEIGHT_INTERRUPTION", 0.10),
		ReclaimPollInterval:  time.Duration(envFloat("KUBESPOT_RECLAIM_POLL_SECONDS", 5.0) * float64(time.Second)),
		ReclaimVerifyTimeout: time.Duration(envFloat("KUBESPOT_RECLAIM_VERIFY_TIMEOUT_SECONDS", 45.0) * float64(time.Second)),
	}
}

func env(key, fallback string) string {
	if v := strings.TrimSpace(os.Getenv(key)); v != "" {
		return v
	}
	return fallback
}

func envInt(key string, fallback int) int {
	v := strings.TrimSpace(os.Getenv(key))
	if v == "" {
		return fallback
	}
	n, err := strconv.Atoi(v)
	if err != nil {
		return fallback
	}
	return n
}

func envFloat(key string, fallback float64) float64 {
	v := strings.TrimSpace(os.Getenv(key))
	if v == "" {
		return fallback
	}
	f, err := strconv.ParseFloat(v, 64)
	if err != nil {
		return fallback
	}
	return f
}

func envBool(key string, fallback bool) bool {
	v := strings.ToLower(strings.TrimSpace(os.Getenv(key)))
	switch v {
	case "1", "true", "yes", "on":
		return true
	case "0", "false", "no", "off":
		return false
	default:
		return fallback
	}
}
