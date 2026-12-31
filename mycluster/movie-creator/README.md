# movie-creator

画像1枚とプロンプトから15秒の動画を作るアプリ（kaitoii11/movie-creator）。kagent 1.x のエージェント4つと、
movie-tools（MCP サーバー）と movie-web（画面）でできている。マニフェストは movie-creator の `deploy/overlays/home`。

いまは **dry-run の形**: LLM（4つのエージェントと画像を見るモデル）は Anthropic を本当に呼ぶが、動画 API（Gemini）は呼ばず、
代わりの映像を使う。1本ごとに LLM の費用がかかる（movie-tools が LLM 込みで $5 で止める。実際の額はまだ測っていない）。

`flux.yaml` の Kustomization は `suspend: true`。下の 1〜4 が済んだら、PR で `suspend: false` にする
（`flux resume` だけだと、apps の同期で Git の `suspend: true` に戻る）。

## 0. 先に確かめること

- **certificates.k8s.io/v1beta1**: Substrate（kagent の土台）は ClusterTrustBundle と PodCertificateRequest の v1beta1 を使う。
  Kubernetes 1.37 では機能ゲートは GA で既定で有効（v1.37.4 のソースで確認）だが、v1beta1 の API は既定では出ていないことがある。
  ```sh
  kubectl api-versions | grep certificates.k8s.io/v1beta1
  ```
  出なければ、コントロールプレーンの `/etc/kubernetes/manifests/kube-apiserver.yaml` に
  `--runtime-config=certificates.k8s.io/v1beta1=true` を足す（kind の e2e ではこの設定で通った）。
- **cgroup の cpuset**: gVisor のワーカーは cpuset のコントローラーが要る（GitHub のランナーでは足す必要があった）。
  各ノードで `cat /sys/fs/cgroup/cgroup.subtree_control` に `cpuset` があるか。NUC ではまだ確かめていない。

## 1. movie-creator 側

- PR をマージして、`main` に `deploy/overlays/home` と GHCR のイメージ（`.github/workflows/images.yml`）がある状態にする。

## 2. kagent を入れる（手で1回）

kagent 1.x は CLI の `kagent install` で入れる（Substrate、証明書の CA、開発用 PostgreSQL、kagent）。
CA の Secret を CLI が作るので、Flux では入れていない。値は `kagent-install/`。

```sh
curl -sL https://kagent.dev/install | bash -s -- --version v1.0.3
export ANTHROPIC_API_KEY=...   # kagent 既定の ModelConfig 用
kagent --config mycluster/movie-creator/kagent-install/config.yaml install --namespace kagent --provider Anthropic --timeout 15m
kubectl get workerpools,harnesses -n kagent
```

- 開発用 PostgreSQL は kagent 名前空間に1台、既定の StorageClass に 500Mi（kagent の文書では本番向きではない）。
- CLI が作る CA は1年で切れ、自動では更新されない（kagent の helm/README.md）。

## 3. Secret を作る（Git には入れない）

```sh
# Flux がリポジトリを読むデプロイキー（flux.yaml の先頭の手順）
flux create secret git movie-creator-git --url=ssh://git@github.com/kaitoii11/movie-creator --namespace=flux-system

# kagent 名前空間（エージェントの LLM と、movie-tools を呼ぶ合言葉）
MCP=$(openssl rand -hex 24)
kubectl -n kagent create secret generic movie-llm-key --from-literal=ANTHROPIC_API_KEY=...
kubectl -n kagent create secret generic movie-mcp-key --from-literal=MCP_API_KEY=$MCP

# movie-creator 名前空間（Flux が後から自分のものにする）
kubectl create namespace movie-creator
kubectl -n movie-creator create secret generic movie-tools-secrets \
  --from-literal=MCP_API_KEY=$MCP --from-literal=INTERNAL_API_KEY=$(openssl rand -hex 24) \
  --from-literal=ANTHROPIC_API_KEY=...          # 画像を見るモデル用
kubectl -n movie-creator create secret generic movie-web-secrets \
  --from-literal=WEB_USERNAME=me --from-literal=WEB_PASSWORD=...
# GHCR の非公開イメージを取ってくる（read:packages だけのトークン）
kubectl -n movie-creator create secret docker-registry ghcr-pull \
  --docker-server=ghcr.io --docker-username=kaitoii11 --docker-password=...
```

状態の表の DB（CloudNativePG の `movie-tools-db`）の Secret は CNPG が作る。

## 4. 同期を始めて確かめる

`flux.yaml` を `suspend: false` にする PR をマージしたら:

```sh
flux get kustomizations movie-creator
kubectl get agents -n kagent
kubectl -n movie-creator get pods,cluster,ingress
```

画面は `https://movie.<tailnet>.ts.net`（Basic 認証）。

## まだ確かめていないこと

- Cilium の NetworkPolicy の下で、サンドボックスのエージェントから movie-tools への MCP 呼び出しが通るか（kind の e2e は kindnet）
- PSA restricted の名前空間で CloudNativePG の Pod が動くか
- kagent の Anthropic で、3役の出力スキーマ（構造化出力）が通るか（movie-creator の README の未確認 8）
