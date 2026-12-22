# RIDE Controller Template · 写一个路由策略

按 [RIDE Controller 统一开发与验收规范](https://github.com/vLLM-HUST/ride/blob/87a50c4819a17c297df68de2ede273e98d3bffa0/docs/reference/CONTROLLER_STANDARD.md)提交。请先看[本例验收表](ACCEPTANCE.md)，区分本机结果与实机证据。

从 [policy.py](src/course_ride_controller/policy.py) 开始。单个 backend 保持原样转发，配置 backends 列表即可观察轮询。运行 [测试](tests/test_smoke.py) 时，RIDE 启动独立进程，CPU 模型替身返回可核对的回执。

- **SDK 在哪里**　[ride/src/ride/sdk](https://github.com/vLLM-HUST/ride/tree/e691386bb18f61354161a216326fc4448b8c6b57/src/ride/sdk) 随 `ride-control-plane` 0.3.4 安装，协议版本 1。[requirements.txt](requirements.txt) 固定源码提交，CI 使用同一入口。
- **策略在哪里生效**　[请求处理](src/course_ride_controller/__main__.py) 调用 prepare_request 和 decide。[适配器](src/course_ride_controller/adapter.py) 只声明模块和角色。
- **下一步**　[Demo](https://github.com/vLLM-HUST/ride-controller-demo/tree/78099bad7254b7c419fc26891f0c3db2bd0b2754) 展示并发与排队。[跨仓库示例](https://github.com/vLLM-HUST/ride/blob/e691386bb18f61354161a216326fc4448b8c6b57/docs/guides/FIRST_CONTROLLER.md) 把两个独立插件串起来。

## 跑通 CPU 冒烟测试

在 Linux 或 WSL 的仓库根目录使用 Python 3.10 或更新版本执行。需要 Git 和 Python 的 `venv` 模块。Ubuntu 上若缺少 `venv`，先安装 `python3-venv`。

```bash
python3 -m venv .venv
source .venv/bin/activate
proxy_exceptions="${no_proxy:-${NO_PROXY:-}}"
export NO_PROXY="127.0.0.1,localhost${proxy_exceptions:+,$proxy_exceptions}"
export no_proxy="$NO_PROXY"
python -m pip install -r requirements.txt .
python -c 'import ride.sdk as s; print(s.__file__, s.PROTOCOL_VERSION)'
python -m unittest discover -s tests -v
```

两条 `export` 让本机回环请求直连，同时保留已有的代理例外。Windows PowerShell 可用 `py -m venv .venv` 建环境，用 `.\.venv\Scripts\python.exe` 执行安装与默认测试。如果设置了 HTTP 代理，也请将 `127.0.0.1` 和 `localhost` 加入 `NO_PROXY`。默认用例从已安装的包读取注册入口，启动真实 Controller 和模型替身，验证配置哈希、身份、请求和状态。

在 Linux 或 WSL 同一虚拟环境执行下面的命令，同时验收 **真实 RIDE local 管理进程 → Controller → CPU 模型替身**，包含启动、请求、停止、后端仍正常、重新启动及再次发送请求。测试自动分配回环端口和临时状态目录。

```bash
RIDE_MANAGED_SMOKE=1 python -m unittest discover -s tests -v
```

## 跟踪一个请求

看 `test_round_robin_two_backends`。测试给两个后端分配独立端口，依次打印 A、B、A、B 的地址。各自的回执编号从 1 开始，因此输出依次为 mock-1、mock-1、mock-2、mock-2。

| 阶段 | 看哪里 |
|---|---|
| Observe | 读取配置的后端与已派发次数。候选列表不表示健康状态 |
| Decide | 锁内调用 `decide(candidates, cursor)`，选择目标并推进游标 |
| Actuate | 锁外使用 PeerClient 转发一次。业务请求无限等待，不重投 |
| Verify | 对照后端回执、`/status` 的 per_backend 和 completed、failed。计数在重启时归零 |

业务配置只能提供 backend 或 backends 之一。若第一个地址不可达，本次请求返回 502，第二个后端保持零次派发，下一条新请求才转向它。模板只监听回环地址，不能直接作为跨机服务使用。

## 实现自己的 Controller

1. 为发行包、模块、`ride.controllers` 注册类型和 SDK 角色取独立名称，同步修改配置与测试。
2. 从 `policy.py` 实现自己的策略，在 `__main__.py` 接入所需的业务状态和观测。保留 `/health`、`/identity`、`/status`，使 RIDE 能读取实际进程的身份和状态。
3. 参考 `tests/test_smoke.py` 的 `specification` 构造配置。SDK 要求绝对配置路径和配置文件的 SHA-256，实例 ID、角色及 endpoint 与实际进程保持一致。补上能触发新行为的请求和失败用例。
4. 在新建的输出目录构建并重新安装这次生成的 wheel，验证改名后的包仍能注册和处理请求。

```bash
python -m pip install build
wheel_dir="$(mktemp -d)"
python -m build --wheel --outdir "$wheel_dir"
python -m pip install --force-reinstall --no-deps "$wheel_dir"/*.whl

mkdir -p evidence
run_dir="$(mktemp -d evidence/run-XXXXXX)"
set -o pipefail
RIDE_MANAGED_SMOKE=1 python -m unittest discover -s tests -v 2>&1 | tee "$run_dir/managed-smoke.log"
```

在 Linux 或 WSL 运行上述托管测试。每次运行使用独立的日志目录。记录包含本次 CPU 模型替身实验的注册配置、启动与重启时 RIDE 回读的 Ready 和身份、停止状态，以及三个请求的响应（经 Controller、停止后直连模型替身、经重启后的 Controller）。

## 课程提交

《大模型推理系统与实践》第 8 讲选做加分项目。为 yancan 负责的 RIDE Control Plane 开发一个插件，最多加 30 分。每位学生还需独立完成 [vLLM-HUST 引擎 MOD 必做项目](https://github.com/vLLM-HUST/vllm-hust-mod-template)。

第 8 讲提交时，在 [实验记录模板](EXPERIMENT.md) 填写日志路径，并另附能触发自己策略的输入和对照结果。真实模型、Ray 和性能验证按选题需要增补。
