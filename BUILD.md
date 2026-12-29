# Blink RP2350-PLUS のビルドと検証

[EvvKoyori-M5StickS3](../EvvKoyori-M5StickS3/BUILD.md) の最新構成に合わせ、シミュレーションを EVV/2（TCP/IP + JSON Lines）と Python ライフサイクル CLI（`simulate.py` + `simulation/server.py`）へ統一しました。

## 構成

| 場所 | 用途 |
| --- | --- |
| [product.json](product.json) | `id: blink-rp2350-plus`。`build_profiles: {target: pico-sdk, simulation: rv32imc}`、`build_runtime: wslc` |
| [build.py](build.py) | `validate` / `prepare` / `build`（Pico SDK UF2 + Wokwi）/ `simulation`（WSLC RV32IMC Renode） |
| [simulate.py](simulate.py) | `start` / `run` / `status` / `test` / `stop` / `logs`（既定ポート `8811`、Bearer トークン付き停止） |
| [simulation/server.py](simulation/server.py) | 共通 `evv_bridge.py` / `evv_http.py` を使い、Renode RV32IMC へトークン認証付き EVV/2 接続 |
| `simulation/firmware.cpp` / `device.py` | 共有 `repos/app/include/blink.h` を RV32IMC mailbox 経由で実行するシミュレーション用入口 |
| `repos/board/board.repl` / `renode.json` | 汎用 RV32IMC ボード定義（実機用 `pico.cpp` / `board.json` と共存） |
| `repos/tools/` | EVV/2 TCP Bridge、共通 HTTP API、WSLC + CMake + Ninja ビルド基盤 |

## コマンド

```powershell
$py = "C:\Users\yasuchika\Documents\Dev\Evv\EmbeddedWorkbench\.venv\Scripts\python.exe"
& $py -m embedded_workbench product validate
& $py -m embedded_workbench sim build
& $py -m embedded_workbench sim start
& $py -m embedded_workbench sim test
& $py -m embedded_workbench sim stop
```

Windows では `Renode.cmd`（または `start.cmd`）で起動し、[WebPanel](http://127.0.0.1:8811/) を開きます。終了は `Stop-Renode.cmd` です。Renode の実行ファイルは `RENODE_EXE` → `RENODE` → `%USERPROFILE%\.cache\evv-renode\windows-x64\renode\renode.exe` → `PATH` の順に探索します。

実機向けビルド（Pico SDK 2.2.0）は `PICO_SDK_PATH` を設定した Linux / WSL 上で以下を実行します。

```sh
python3 build.py --flash-mb 4   # または 16
```

## 検証範囲と制約（バイナリ透過性について）

- **共有ロジック検証（EVV/2 + Renode RV32IMC）**: `simulate.py test` は共有 `Blink` アプリ（`repos/app/include/blink.h`）を RV32IMC で実行し、500 ms ↔ 125 ms の切り替え・接点状態（`contact`）・エッジ回数・HTTP 400 応答を確認します。
- **実機用 UF2 のバイナリ透過**: 現時点で RP2350（Cortex-M33 / Hazard3）用の実機 UF2 をそのまま動かす Renode SoC モデルは未整備のため、シミュレーションは RV32IMC による別ビルドでのアプリ検証です。実機の配線・クロック・電気特性は UF2 を実機へ書き込んで確認してください。
