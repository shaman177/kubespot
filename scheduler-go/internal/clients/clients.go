package clients

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"math"
	"net/http"
	"net/url"
	"strconv"
	"time"

	"github.com/shaman177/kubespot/scheduler-go/internal/config"
)

// MLClient calls the ML Forecasting Service (:8000).
type MLClient struct {
	BaseURL string
	HTTP    *http.Client
}

type PredictRequest struct {
	NodeName            string  `json:"node_name"`
	CPUNow              float64 `json:"cpu_now"`
	CPU1mAgo            float64 `json:"cpu_1m_ago"`
	CPU5mAvg            float64 `json:"cpu_5m_avg"`
	RAMAvailMB          float64 `json:"ram_avail_mb"`
	MemoryNowPct        float64 `json:"memory_now_pct"`
	Memory5mAvgPct      float64 `json:"memory_5m_avg_pct"`
	AllocatableCPUCores float64 `json:"allocatable_cpu_cores,omitempty"`
	AllocatableMemoryMB float64 `json:"allocatable_memory_mb,omitempty"`
	PodCount            int     `json:"pod_count"`
	CorrelationID       string  `json:"correlation_id,omitempty"`
	Record              bool    `json:"record"`
}

type PredictResponse struct {
	NodeName          string  `json:"node_name"`
	Model             string  `json:"model"`
	ModelVersion      string  `json:"model_version"`
	Source            string  `json:"source"`
	PredictedCPU5m    float64 `json:"predicted_cpu_5m"`
	PredictedMemory5m float64 `json:"predicted_memory_5m"`
	SpareCPUPct       float64 `json:"spare_cpu_pct"`
	SpareMemoryMB     float64 `json:"spare_memory_mb"`
	SuitabilityScore  float64 `json:"suitability_score"`
}

// SafetyClient validates every scheduler and reclaimer action (:8003).
type SafetyClient struct {
	BaseURL string
	HTTP    *http.Client
}

type ValidateRequest struct {
	ActionID           string           `json:"action_id"`
	CorrelationID      string           `json:"correlation_id"`
	ActionType         string           `json:"action_type"`
	Source             string           `json:"source"`
	Workload           map[string]any   `json:"workload"`
	TargetNode         string           `json:"target_node,omitempty"`
	RequestedResources map[string]any   `json:"requested_resources,omitempty"`
	Victims            []map[string]any `json:"victims,omitempty"`
	Context            map[string]any   `json:"context,omitempty"`
}

type ValidateResponse struct {
	Verdict      string           `json:"verdict"`
	ReasonCode   string           `json:"reason_code"`
	Message      string           `json:"message"`
	RulesVersion string           `json:"rules_version"`
	Checks       []map[string]any `json:"checks"`
}

// BackendClient writes decisions, actions, and audit logs to Backend (:8080).
type BackendClient struct {
	BaseURL string
	Token   string
	HTTP    *http.Client
}

// PrometheusClient queries node_exporter metrics.
type PrometheusClient struct {
	QueryURL         string
	NodeExporterPort int
	HTTP             *http.Client
}

func NewHTTPClient(timeout time.Duration) *http.Client {
	if timeout <= 0 {
		timeout = 5 * time.Second
	}
	return &http.Client{Timeout: timeout}
}

func NewFromConfig(cfg config.Settings) (*MLClient, *SafetyClient, *BackendClient, *PrometheusClient) {
	c := NewHTTPClient(cfg.HTTPTimeout)
	return &MLClient{BaseURL: cfg.MLServiceURL, HTTP: c},
		&SafetyClient{BaseURL: cfg.SafetyURL, HTTP: c},
		&BackendClient{BaseURL: cfg.BackendURL, Token: cfg.InternalToken, HTTP: c},
		&PrometheusClient{QueryURL: cfg.PrometheusURL, NodeExporterPort: cfg.NodeExporterPort, HTTP: c}
}

func doJSON(client *http.Client, method, endpoint, token, cid string, body any, out any) error {
	var rawBody []byte
	var err error
	if body != nil {
		rawBody, err = json.Marshal(body)
		if err != nil {
			return err
		}
	}
	var lastErr error
	for attempt := 0; attempt < 3; attempt++ {
		var r io.Reader
		if rawBody != nil {
			r = bytes.NewReader(rawBody)
		}
		req, err := http.NewRequest(method, endpoint, r)
		if err != nil {
			return err
		}
		req.Header.Set("Content-Type", "application/json")
		if cid != "" {
			req.Header.Set("X-Correlation-ID", cid)
		}
		if token != "" {
			req.Header.Set("Authorization", "Bearer "+token)
		}
		resp, err := client.Do(req)
		if err != nil {
			lastErr = err
			time.Sleep(time.Duration(150*(attempt+1)) * time.Millisecond)
			continue
		}
		respBytes, readErr := io.ReadAll(resp.Body)
		resp.Body.Close()
		if readErr != nil {
			lastErr = readErr
			continue
		}
		if resp.StatusCode >= 500 {
			lastErr = fmt.Errorf("upstream HTTP %d: %s", resp.StatusCode, string(respBytes))
			time.Sleep(time.Duration(150*(attempt+1)) * time.Millisecond)
			continue
		}
		if resp.StatusCode >= 400 {
			return fmt.Errorf("HTTP %d: %s", resp.StatusCode, string(respBytes))
		}
		if out != nil && len(respBytes) > 0 {
			if err := json.Unmarshal(respBytes, out); err != nil {
				return err
			}
		}
		return nil
	}
	return lastErr
}

func (m *MLClient) Predict(req PredictRequest, cid string) (*PredictResponse, error) {
	var out PredictResponse
	endpoint := m.BaseURL
	if len(endpoint) < 8 || endpoint[len(endpoint)-8:] != "/predict" {
		endpoint += "/predict"
	}
	if err := doJSON(m.HTTP, http.MethodPost, endpoint, "", cid, req, &out); err != nil {
		return nil, err
	}
	return &out, nil
}

func (s *SafetyClient) Validate(req ValidateRequest, cid string) (*ValidateResponse, error) {
	var out ValidateResponse
	if err := doJSON(s.HTTP, http.MethodPost, s.BaseURL+"/validate", "", cid, req, &out); err != nil {
		return nil, err
	}
	return &out, nil
}

func (b *BackendClient) PostDecision(payload map[string]any, cid string) error {
	return doJSON(b.HTTP, http.MethodPost, b.BaseURL+"/internal/v1/decisions", b.Token, cid, payload, nil)
}

func (b *BackendClient) CreateAction(payload map[string]any, cid string) error {
	return doJSON(b.HTTP, http.MethodPost, b.BaseURL+"/internal/v1/actions", b.Token, cid, payload, nil)
}

func (b *BackendClient) UpdateAction(actionID string, payload map[string]any, cid string) error {
	return doJSON(b.HTTP, http.MethodPatch, b.BaseURL+"/internal/v1/actions/"+actionID, b.Token, cid, payload, nil)
}

func (b *BackendClient) PostAudit(payload map[string]any, cid string) error {
	return doJSON(b.HTTP, http.MethodPost, b.BaseURL+"/internal/v1/audit", b.Token, cid, payload, nil)
}

func (p *PrometheusClient) Query(promql string) map[string]float64 {
	out := map[string]float64{}
	u, err := url.Parse(p.QueryURL)
	if err != nil {
		return out
	}
	q := u.Query()
	q.Set("query", promql)
	u.RawQuery = q.Encode()

	resp, err := p.HTTP.Get(u.String())
	if err != nil {
		return out
	}
	defer resp.Body.Close()
	if resp.StatusCode >= 400 {
		return out
	}
	var parsed struct {
		Data struct {
			Result []struct {
				Metric map[string]string `json:"metric"`
				Value  []any             `json:"value"`
			} `json:"result"`
		} `json:"data"`
	}
	if err := json.NewDecoder(resp.Body).Decode(&parsed); err != nil {
		return out
	}
	for _, item := range parsed.Data.Result {
		if len(item.Value) < 2 {
			continue
		}
		strVal, ok := item.Value[1].(string)
		if !ok {
			continue
		}
		v, err := strconv.ParseFloat(strVal, 64)
		if err != nil || math.IsNaN(v) || math.IsInf(v, 0) {
			continue
		}
		out[item.Metric["instance"]] = v
	}
	return out
}

func (p *PrometheusClient) Lookup(series map[string]float64, ip, name string) (float64, bool) {
	keys := []string{name}
	if ip != "" {
		keys = append([]string{fmt.Sprintf("%s:%d", ip, p.NodeExporterPort), ip}, keys...)
	}
	for _, k := range keys {
		if v, ok := series[k]; ok {
			return v, true
		}
	}
	return 0, false
}
