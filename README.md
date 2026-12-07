# 通拍 · 社区室内乐同曲编制换谱会签

纸港社区室内乐团由一名排练统筹、三名常驻分谱员和轮值听评人组成。原来用 `纸港排练选谱排序.csv` 收同曲不同编制，分谱与授权窗口另作纸记。评审可靠度不同，只有拟定乐器也常被当作实际到位，旧借谱确认可能过期。通拍关联原作编制、听评可靠度、真实声部分工和实际授权回执。演示为自制的虚构曲名与引用，项目只存元数据。

## 启动

```bash
cp .env.example .env
docker compose up -d --build --wait
docker compose exec -T backend python -m scripts.seed_demo
curl -fsS http://localhost:18668/health
```

网关、FastAPI、数据库为 18668/19668/18168，另有 worker 和 Redis。OpenAPI 在 `/openapi.json`。本地装后端依赖，配置 `PROJECT_ID`、`DATABASE_URL`、`REDIS_URL`、`JWT_SECRET`，运行 `uvicorn main:app` 和 `python -m core.queue_worker`。领域文件与 SQL 分别位于 backend 中 domain 与 migrations。种子含一首原作练习、两种编制和三条听评标定。MIT License。

主管 `admin / admin-wangxu-demo` 录版本、借谱权和独立签发；排练员 `operator / operator-wangxu-demo` 收真实听票、实到声部和分谱回执；观察员 `viewer / viewer-wangxu-demo` 核单。经 `/auth/login` 获取 JWT Bearer。

## 排练流程

1. 18:00 读取虚构曲 `PIECE-HARBOR` 的三声版本 `ED-SHORT` 和 `ED-ROOM`。
2. 18:15 锁定本次候选和旋律、中声、低声部，记录排练日期。
3. 18:25 收两位听评者的完整排序，依据历史成对次序一致度做加权 Borda。
4. 18:35 来了新听票，旧结果只能供查，重跑模型后才可选版本。
5. 18:45 真实分谱员确认实际乐手与所选版本的逐声回执。缺低声时拒绝冻结。
6. 19:00 检查写明所选编制和覆盖演出时间的借谱凭证。未覆盖排练时点仍拒。
7. 19:10 补授权后由独立统筹签发本次换谱册。
8. 排练后导赏只展示两张听票样票：评委逐条提交公开同意或撤回，系统按剩余有效授权原子重选。

## 导赏样票

每场排练的导赏最多放两张样票，且必须是两位不同评委本人的原票。同意公开与撤回都写入按评委单调递增的 `decision_seq` 授权台账：序号只进不退，迟到的旧序号记录一律 409 拒绝，撤回的票不会被旧同意重新带出。每次提交与出样在同一事务内完成——撤回生效即撤下含该张票的整对样票，再按剩余授权重选；有效公开授权不足两人时样票留空，绝不只发一张或重复一张。

选票按 Kendall tau 成对逆序距离比较，每张票只跟与自己较像的那张样票比。样票对依次最小化：(1) 全场最近样票距离之和，让多数人看到接近自己的排法；(2) 最大最近距离，把离两张样票都很远的人尽量拉近；(3) 评委编码字典序以保证结果确定。快照对每张票给出最近样票与距离，达到半数以上成对不一致的标记为离两张样票都远；未授权或已撤回的票只显示这些指标，排序本身不外泄。历史快照按 `showcase_revision` 逐次定格，接口为 `POST /rehearsals/{code}/showcase/consents`、`POST /rehearsals/{code}/showcase/withdrawals` 和 `GET /rehearsals/{code}/showcase`。

历史参照成对一致率以 Beta(1,1) 先验平滑，实时排序权重为 0.25+0.75×可靠度。对所有候选加权 Borda，确定性并列排序，保留票修订及数据摘要。声部枚举在 `scores.py`；总谱打印、授权最新状态和声部到位分别由 `prints.py`、`scores.py` 和 `partbooks.py` 控制。

## 目录结构

```text
├── backend/                 FastAPI 应用、业务处理和后台任务
│   ├── main.py              应用入口，注册 API 路由并在启动时执行数据库迁移
│   ├── Dockerfile           构建 API 和 worker 共用的 Python 镜像
│   ├── requirements.txt     Python 依赖清单
│   ├── core/                运行配置、权限、数据库、审计与任务队列
│   │   ├── config.py        读取数据库、Redis 和应用运行配置
│   │   ├── auth_routes.py   登录和身份查询接口
│   │   ├── jobs.py          后台任务入队与状态查询
│   │   └── queue_worker.py  从 PostgreSQL 取任务，执行后记录结果并更新 Redis 心跳
│   ├── domain/              室内乐曲目、编制听评、实际声部和授权会签
│   │   ├── routes.py        业务 API 的路由入口
│   │   ├── scores.py        维护曲目及不同编制的曲谱目录
│   │   ├── rankings.py      根据听评可靠度整理更换编制的优先级
│   │   ├── prints.py        核对真实声部与授权后签收排练分谱
│   │   ├── rehearsals.py    建立排练场次并收集候选编制的完整听评排序
│   │   ├── showcases.py     公开授权台账与两张导赏样票的确定性重选
│   │   ├── tasks.py         为 worker 注册本项目的异步任务
│   │   └── seed.py          准备业务演示数据
│   ├── migrations/          按编号执行的 PostgreSQL 迁移，覆盖曲谱目录、听评投票、实际声部和导赏授权
│   │   ├── 001_core.sql     创建账号、审计事件和任务队列表
│   │   └── 040_ballot_showcase.sql 创建评委公开授权台账与样票快照表
│   └── scripts/             演示环境初始化命令
│       └── seed_demo.py     初始化演示账号并导入业务样例
├── gateway/                 Nginx 网关配置
│   └── default.conf         转发 HTTP 请求到 API，并限制登录频率
├── .env.example             本地启动所需的环境变量示例
└── docker-compose.yml       编排网关、API、worker、PostgreSQL 与 Redis
```
