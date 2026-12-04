# 智游东盟 · SmartTravel ASEAN（H5）

## 产品
面向东盟入境游客的桂林—阳朔行程智能体。用户多为境外用户，常处弱网/离线，语言非中文。

## 核心链路
选来源与偏好 → AI 对话生成行程 → 时间轴/日程查看与调整 → 中文对照卡 → 分享 / 离线。

## 模式
Operate（访客可先体验，登录后保存与同步）。

## 语言
zh-CN / en / th-TH / vi-VN 四语；泰语当前仅覆盖 common / chat / errors，其余回退英文并顶部提示。

## 设计真源
`docs/design/设计文档_智游东盟_H5_v1.0.md`、`docs/design/openapi_智游东盟_v1.0.yaml`，以及设计文档的视觉 token 约定。

## 约束
Vue 3 + TS + Vite、Vant 4、Pinia、vue-i18n 9；本地打包、无 CDN、前端不持任何 key。
视觉世界：海盐青蓝 #0C6E75、浅档 #2FA4B0、珊瑚橙 #FF7A59（仅 logo 描边与小面积印章）、冷白底 #F8FAF9、正文 #14313A、次要文字 #5C6C68、警告 #C97B2E、危险 #C0453C、成功 #1F9D74；圆角 16、轻阴影、卡片间距 12。
