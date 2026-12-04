# 图片资源目录

本站所有位图统一放在这里，组件里通过 `import` 引入（Vite 会做哈希与产物优化），**不要**在模板里写远程图片地址。

```ts
import heroJpg from '@/assets/images/home/guangxi-hero-1600.jpg'
import heroWebp from '@/assets/images/home/guangxi-hero-1600.webp'
```

## 目录约定

| 目录 | 用途 |
| --- | --- |
| `home/` | 首页头部大图、首页示例位 |
| `destinations/` | 目的地卡片、目的地头图 |
| `poi/`（待建） | 行程站点缩略图 |
| `share/`（待建） | 分享卡片封图 / OG 图 |
| `states/`（待建） | 空态、离线、错误态插画 |

## 命名规范

`<主体>-<用途或变体>-<宽度>.jpg`，全小写、连字符分词，不用中文、空格和大写。

- `guangxi-hero-1600.jpg` — 首页头部
- `yangshuo-yulong-river-card-800.jpg` — 目的地卡片
- `guilin-rice-noodle-poi-400.jpg` — 站点缩略图

同一张图输出 `.jpg` + `.webp` 两份，文件名主干保持一致，便于 `<picture>` 回退。

## 规格

- jpg：quality 80、progressive、optimize；同尺寸另出 webp（quality 80）。
- 尺寸族：`800` / `1600` 两档，按容器最大展示宽度 ×2 取（首页头部 1600、卡片 800）。
- 首页头部：源图 16:9，1600×900。展示容器目标比例 ≈1.70（375×220），用 `object-fit: cover` 居中裁切，两侧各裁约 2%，不会切到画面顶部文案与底部主体。
- 单文件建议 ≤ 250KB；首页头图尺寸大，放宽到 ≈400KB（当前 jpg 395KB / webp 335KB），其它图超出时先降质量到 75，再考虑降尺寸。
- 一律提供 `alt`（走 i18n key）；纯装饰图写 `alt=""` 并加 `aria-hidden="true"`。

## 引用示例

```html
<picture>
  <source type="image/webp" :srcset="heroWebp" />
  <img :src="heroJpg" :alt="$t('home.heroAlt')" width="1600" height="900" decoding="async" />
</picture>
```

## 待补图片位

1. ✅ 首页头部大图 —— `home/guangxi-hero-1600.jpg` / `.webp`
2. ✅ 首页「畅游广西」横幅 —— `home/banner-guangxi-full-1600.jpg` / `.webp`；整图未裁切，来源见 `home/README.md`
3. 首页目的地卡片：桂林、南宁、柳州 3 张实景图；其余 11 市占位，来源见 `destinations/README.md`
4. 分享页封面 / OG 图（1200×630，`share/`）
5. 行程站点缩略图（1:1，400 宽，`poi/`）
6. 空态与错误态插画（`states/`）：行程为空、离线、分享失效
7. 登录 / 注册页侧图（可选，`home/`）
