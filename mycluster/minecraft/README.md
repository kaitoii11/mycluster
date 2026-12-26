# Minecraft + Mindcraft (AI プレイヤー)

Minecraft Java 版サーバー (itzg/minecraft チャート) と、LLM で動く AI プレイヤー
[Mindcraft](https://github.com/mindcraft-bots/mindcraft) を `minecraft` namespace で動かす。

| もの | 中身 |
|---|---|
| サーバー | `helm-release.yaml` (チャート 5.4.1、イメージ `itzg/minecraft-server:2026.12.1-java21`、Minecraft 1.21.6、Longhorn `longhorn-2replicas` 5Gi) |
| AI プレイヤー | `mindcraft/` (Mindcraft v0.2.0、ボット名 `andy`、OpenRouter 経由で `openai/gpt-5.4-mini`) |
| イメージのビルド | `.github/workflows/mindcraft-image.yaml` と `images/mindcraft/Dockerfile` |

## 動かすまでの手順

1. **Mindcraft のイメージを作る。** Mindcraft には公開イメージがないので、Actions の
   `mindcraft-image` を手動実行する (`ref` は `v0.2.0`)。`ghcr.io/kaitoii11/mindcraft:v0.2.0` ができる。
   GHCR の新しいパッケージは非公開で作られるので、パッケージの設定で公開にするか、
   `imagePullSecrets` を足す。
2. **API キーの Secret を作る。** このリポジトリは公開なので Secret はコミットしない。
   ```sh
   kubectl -n minecraft create secret generic mindcraft-llm \
     --from-literal=OPENROUTER_API_KEY='<OpenRouter の API キー>'
   ```
   Secret ができるまで Mindcraft の Pod は `CreateContainerConfigError` で待つ。
3. **EULA に同意する。** `helm-release.yaml` の `minecraftServer.eula` を自分で `"TRUE"` にする。
   `"FALSE"` の間はチャートがサーバーの Deployment を作らない。
4. **つなぐ。** `kubectl -n minecraft get svc minecraft` の EXTERNAL-IP (MetalLB) の 25565 番に、
   Minecraft 1.21.6 のクライアントで接続する。チャットで `andy` に話しかけると動く。

## 決めてあること

- **offline モード:** ボットに Microsoft アカウントが要らない代わりに、誰でも任意の名前で入れる。
  サーバーは家の LAN (MetalLB) にだけ出していて、Tailscale には出していない。
- **コード実行は無効:** `allow_insecure_coding: false`。LLM が書いた JavaScript は実行されない
  (Mindcraft 公式も、有効にするなら公開サーバーにつながないよう警告している)。
- **画像は送らない:** `allow_vision` と `render_bot_view` は false (ヘッドレスで動かすのと、トークン節約のため)。
- **NetworkPolicy:** Mindcraft の Pod へは接続させない。外へは DNS、同じ namespace の
  Minecraft サーバー、プライベート IP 以外の 443 番 (LLM API) だけ。
- **非 root:** Mindcraft は uid 1000 (`node`) で動かす。記憶はコンテナ内なので Pod を作り直すと消える。

## MindServer の UI

Mindcraft の UI (8080) は Pod 内の localhost でしか待ち受けないので、見るときは
`kubectl -n minecraft port-forward deploy/mindcraft 8080:8080` を使う。

## モデルを変える

`mindcraft/profiles/andy.json` の `model` を書き換える。形式は `openrouter/<OpenRouter のモデル ID>`。
他のプロバイダ (Anthropic など) にするときは、`deployment.yaml` の環境変数名
(`ANTHROPIC_API_KEY` など) と Secret のキーも合わせて変える。
