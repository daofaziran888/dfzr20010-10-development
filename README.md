# 体育赛事编排调度服务

赛程主管、裁判组和代表队通过调度服务管理比赛项目、场次编排、成绩录入和排名计算，确保每个赛项的赛程不冲突、成绩可溯源。

运行 `make setup` 安装依赖，`make run` 启动服务。OpenAPI 规范位于 `/openapi.json`，交互式接口文档位于 `/docs`。运行 `make test` 检查服务契约。

```sh
curl http://127.0.0.1:8000/api/health
curl -X POST http://127.0.0.1:8000/api/dispatch/jobs -H 'Content-Type: application/json' -d '{"reference":"RADIO-017","message":"发送排期"}'
curl -X POST http://127.0.0.1:8000/api/dispatch/claim -H 'Content-Type: application/json' -d '{"worker":"node-01"}'
curl http://127.0.0.1:8000/api/dispatch/jobs
```

用领取响应中的 `id` 与 `token` 向 `POST /api/dispatch/jobs/{id}/ack` 发送完成回执。租约有效期为 60 秒。重复投递相同编号及内容会返回原记录，编号冲突或租约失效返回 HTTP 409。数据保存在 `backend/runtime/`。`POST /api/intake/{模块}` 按各模块的字段契约登记资料。

## 裁判签报委托

主裁离开裁判席时，用签报委托把未完成的签报按场次和比赛组转交替岗人，成绩确认时凭签报回执判定谁有资格签署。

```sh
# 1. 签发委托：只对「男子100米 / A组 vs B组」这一组成立
curl -X POST http://127.0.0.1:8000/api/intake/referee_delegation -H 'Content-Type: application/json' \
  -d '{"签报编号":"SIG-100","原裁判":"周裁判","替岗人":"孙裁判","场次":"男子100米","比赛组":"A组 vs B组"}'
# 2. 原裁判交出裁判席，替岗人在同一场接替
curl -X POST http://127.0.0.1:8000/api/referee_delegation/1/actions -H 'Content-Type: application/json' -d '{"action":"交席"}'
curl -X POST http://127.0.0.1:8000/api/referee_delegation/1/actions -H 'Content-Type: application/json' -d '{"action":"接岗","values":{"上岗时间":"2026-09-01 09:40"}}'
# 3. 两位裁判的待办里都能看到这组成绩
curl http://127.0.0.1:8000/api/score_entry/todos/%E5%91%A8%E8%A3%81%E5%88%A4
curl http://127.0.0.1:8000/api/score_entry/todos/%E5%AD%99%E8%A3%81%E5%88%A4
# 4. 替岗人凭委托续签；同一成绩只允许一人完成签报
curl -X POST http://127.0.0.1:8000/api/score_entry/5/signoff -H 'Content-Type: application/json' \
  -d '{"values":{"签报人":"孙裁判","委托签报":"SIG-100"}}'
# 5. 查回原签报人；后续换班不会改写当时裁判
curl http://127.0.0.1:8000/api/score_entry/5/signoff
```

- 成绩登记的 `比赛组` 缺省归入「默认组」；委托必须写明比赛组，场次或比赛组不符一律不能签。
- 委托签发后替岗人即视为在本场登记上岗；`交席` 之前签报仍归原裁判，`交席` 之后原裁判再提交会被拒。
- 签报完成后写入不可改写的 `签报回执`（原裁判、签报人、场次、比赛组、委托编号），重复签署返回「同一成绩只允许一人签报」。
- 已确认的历史成绩没有回执的，`GET /api/score_entry/{id}/signoff` 按登记时的负责人回填原裁判。
