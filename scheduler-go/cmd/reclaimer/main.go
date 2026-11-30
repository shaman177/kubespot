package main

import (
	"context"
	"fmt"
	"log"
	"net/http"
	"os"
	"os/signal"
	"syscall"

	"k8s.io/client-go/kubernetes"
	"k8s.io/client-go/rest"
	"k8s.io/client-go/tools/clientcmd"

	"github.com/shaman177/kubespot/scheduler-go/internal/clients"
	"github.com/shaman177/kubespot/scheduler-go/internal/config"
	"github.com/shaman177/kubespot/scheduler-go/internal/reclaimer"
)

func buildKubeClient() (kubernetes.Interface, error) {
	restCfg, err := rest.InClusterConfig()
	if err != nil {
		loadingRules := clientcmd.NewDefaultClientConfigLoadingRules()
		kubeConfig := clientcmd.NewNonInteractiveDeferredLoadingClientConfig(loadingRules, &clientcmd.ConfigOverrides{})
		restCfg, err = kubeConfig.ClientConfig()
		if err != nil {
			return nil, err
		}
	}
	return kubernetes.NewForConfig(restCfg)
}

func startOpsServer(addr string) {
	mux := http.NewServeMux()
	mux.HandleFunc("/healthz", func(w http.ResponseWriter, _ *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(`{"status":"ok","service":"kubespot-reclaimer","version":"1.0.0"}`))
	})
	mux.HandleFunc("/readyz", func(w http.ResponseWriter, _ *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(`{"status":"ready","service":"kubespot-reclaimer"}`))
	})
	mux.HandleFunc("/metrics", func(w http.ResponseWriter, _ *http.Request) {
		w.Header().Set("Content-Type", "text/plain; version=0.0.4")
		_, _ = fmt.Fprintln(w, "# TYPE kubespot_reclaimer_up gauge\nkubespot_reclaimer_up 1")
	})
	go func() {
		if err := http.ListenAndServe(addr, mux); err != nil {
			log.Printf("reclaimer ops server exited: %v", err)
		}
	}()
}

func main() {
	cfg := config.Load()
	logger := log.New(os.Stdout, "", 0)

	kube, err := buildKubeClient()
	if err != nil {
		logger.Fatalf("failed to build kubernetes client: %v", err)
	}

	if cfg.MetricsAddr == ":8090" {
		cfg.MetricsAddr = ":8091"
	}
	startOpsServer(cfg.MetricsAddr)

	_, safety, backend, _ := clients.NewFromConfig(cfg)
	ctrl := reclaimer.NewController(cfg, kube, safety, backend, logger)

	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGINT, syscall.SIGTERM)
	defer stop()

	if err := ctrl.Run(ctx); err != nil {
		logger.Fatalf("reclaimer exited: %v", err)
	}
}
