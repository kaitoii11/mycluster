# kubeadm の制御プレーンと kube-proxy を Prometheus から取れるようにする

kube-prometheus-stack は etcd、kube-scheduler、kube-controller-manager、kube-proxy のメトリクスを
ノードの IP で取りに行く。kubeadm の既定ではこれらが 127.0.0.1 でしか待ち受けていないので、
Prometheus の Pod から届かず、`TargetDown`、`etcdMembersDown`、`etcdInsufficientMembers`、
`KubeSchedulerInstanceUnreachable`、`KubeControllerManagerInstanceUnreachable`、
`KubeProxyInstanceUnreachable` が鳴り続ける。

監視側（`mycluster/prometheus/helm-release.yaml`、chart 86.2.1 の既定）は正しく、直すのはノード側の待ち受けアドレス。
Flux では static pod と kubeadm の設定を変えられないので、ここに手順を残す。

| 対象 | 取りに行く先 | kubeadm の既定 | 変えたあと |
|---|---|---|---|
| kube-controller-manager | `https://192.168.11.40:10257` | `--bind-address=127.0.0.1` | `--bind-address=0.0.0.0` |
| kube-scheduler | `https://192.168.11.40:10259` | `--bind-address=127.0.0.1` | `--bind-address=0.0.0.0` |
| etcd | `http://192.168.11.40:2381` | `--listen-metrics-urls=http://127.0.0.1:2381` | `--listen-metrics-urls=http://127.0.0.1:2381,http://192.168.11.40:2381` |
| kube-proxy（両ノード） | `http://<ノード IP>:10249` | `metricsBindAddress` 未設定（127.0.0.1:10249） | `metricsBindAddress: 0.0.0.0:10249` |

## 外に出るものと影響

- **controller-manager と scheduler:** HTTPS で、`/metrics` は認証・認可つき（Prometheus はサービスアカウントのトークンで読む）。
  0.0.0.0 で待ち受けても、トークンを持たない人は中身を読めない。
- **etcd:** メトリクス用の口は平文 HTTP で認証が無い。出るのは `/metrics` とヘルスチェックだけで、etcd のデータ（キーと値）は読めない。
  0.0.0.0 ではなくノード IP（192.168.11.40）だけに足すので、家の LAN からは読めるが Pod 用のネットワークには出さない。
  - 先頭を `http://127.0.0.1:2381` のままにしているのは、kubeadm が etcd の liveness/readiness probe の宛先を
    `listen-metrics-urls` の最初の URL から決めるため。順番を入れ替えないこと。
  - LAN にも出したくない場合の選択肢:
    1. HTTPS にしてクライアント証明書で読む（etcd の証明書を Prometheus に Secret で渡す。kubeadm の証明書更新のたびに Secret も入れ替えが要る）
    2. etcd は監視しない（HelmRelease の values に `kubeEtcd.enabled: false`。etcd のアラートは無くなる）
- **kube-proxy:** 平文 HTTP で認証が無い。両ノードの全インターフェースで 10249 を待ち受ける。
- master の IP（192.168.11.40）を変えたら、etcd の `listen-metrics-urls` も変えること。
- ufw などのファイアウォールを使っている場合は 2381、10249、10257、10259 を Pod の CIDR から通す。

## 手順

master（192.168.11.40）で、1台ずつ行う。etcd の再起動中は数秒〜数十秒 API サーバーが応答しない。

### 1. kubeadm-config（ClusterConfiguration）を直す

`kubeadm upgrade` は static pod のマニフェストをこの ConfigMap から作り直すので、ここに書いておけばアップグレードで戻らない。

```shell
kubectl -n kube-system get cm kubeadm-config -o yaml > ~/kubeadm-config-backup-$(date +%Y%m%d).yaml
kubectl -n kube-system get cm kubeadm-config -o jsonpath='{.data.ClusterConfiguration}' | head -3
```

`apiVersion: kubeadm.k8s.io/v1beta4` であることを確かめる（v1beta4 では `extraArgs` は `name` と `value` のリスト）。

```shell
kubectl -n kube-system edit cm kubeadm-config
```

`data.ClusterConfiguration` の中に次を足す。すでに `extraArgs` があるときは、そのリストに足す（同じ `name` を2つ書かない）。

```yaml
    controllerManager:
      extraArgs:
      - name: bind-address
        value: 0.0.0.0
    scheduler:
      extraArgs:
      - name: bind-address
        value: 0.0.0.0
    etcd:
      local:
        # dataDir など既存の項目はそのまま残す
        extraArgs:
        - name: listen-metrics-urls
          value: http://127.0.0.1:2381,http://192.168.11.40:2381
```

### 2. いま動いている static pod のマニフェストを直す

ConfigMap を変えただけでは、いまの Pod は変わらない。マニフェストを書き換えると kubelet が Pod を作り直す。
バックアップは `/etc/kubernetes/manifests` の外に置く（中に置くと kubelet が読んでしまう）。

```shell
BK=/root/manifests-backup-$(date +%Y%m%d)
sudo mkdir -p "$BK" && sudo cp /etc/kubernetes/manifests/*.yaml "$BK"/

sudo sed -i 's|--bind-address=127.0.0.1|--bind-address=0.0.0.0|' /etc/kubernetes/manifests/kube-controller-manager.yaml
sudo sed -i 's|--bind-address=127.0.0.1|--bind-address=0.0.0.0|' /etc/kubernetes/manifests/kube-scheduler.yaml
sudo sed -i 's|--listen-metrics-urls=http://127.0.0.1:2381$|--listen-metrics-urls=http://127.0.0.1:2381,http://192.168.11.40:2381|' /etc/kubernetes/manifests/etcd.yaml

sudo grep -n -- '--bind-address\|--listen-metrics-urls' /etc/kubernetes/manifests/*.yaml
```

Pod が作り直されて Ready になるのを待つ。

```shell
kubectl -n kube-system get pod -l tier=control-plane -o wide -w
```

### 3. kube-proxy の ConfigMap を直す

kube-proxy の設定は ConfigMap `kube-proxy` にあり、`kubeadm upgrade` はこの ConfigMap の中身を読んで使うので、ここを直せば戻らない。

```shell
kubectl -n kube-system get cm kube-proxy -o yaml > ~/kube-proxy-cm-backup-$(date +%Y%m%d).yaml
kubectl -n kube-system edit cm kube-proxy
```

`data.config.conf` の `metricsBindAddress` を次にする（`""` になっていれば書き換える）。

```yaml
    metricsBindAddress: 0.0.0.0:10249
```

```shell
kubectl -n kube-system rollout restart ds kube-proxy
kubectl -n kube-system rollout status ds kube-proxy
```

## 確かめる

```shell
# ノードで待ち受けアドレスを見る（master）
sudo ss -ltnp | grep -E ':(2381|10249|10257|10259)\b'

# Prometheus から見た状態（数分待つ）
kubectl -n prometheus-system port-forward svc/prometheus-kube-prometheus-prometheus 9090 &
curl -s 'http://localhost:9090/api/v1/query' \
  --data-urlencode 'query=up{job=~"kube-etcd|kube-scheduler|kube-controller-manager|kube-proxy"}' | jq -r '.data.result[] | "\(.metric.job) \(.metric.instance) \(.value[1])"'
```

すべて `1` になれば、`TargetDown` などは数分で解消する。Grafana Cloud でも `up{cluster="home"} == 0` で確かめられる。

アップグレードの前には `sudo kubeadm upgrade diff <新しいバージョン>` で、上の3つの引数が消えないことを確かめる
（controller-manager と scheduler の probe の宛先が 127.0.0.1 から空（Pod の IP）に変わる差分は出てよい）。

## 戻す

```shell
# static pod をバックアップに戻す（kubelet が作り直す）
sudo cp "$BK"/kube-controller-manager.yaml "$BK"/kube-scheduler.yaml "$BK"/etcd.yaml /etc/kubernetes/manifests/

# kubeadm-config と kube-proxy の ConfigMap は、edit で足した行を消す（バックアップの YAML は見比べ用）
kubectl -n kube-system edit cm kubeadm-config
kubectl -n kube-system edit cm kube-proxy
kubectl -n kube-system rollout restart ds kube-proxy
```
