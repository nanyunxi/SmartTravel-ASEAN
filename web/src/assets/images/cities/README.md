# 广西 14 城城市插画

> 智游东盟目的地板块 · 统一城市插画系列  
> 生成日期：2026-11-26  
> 落盘目录：`web/src/assets/images/cities/`

## 来源与生成方式

- **来源**：依据任务提供的 14 城地标清单与项目现有设计令牌原创绘制；未使用远程图片、照片、第三方位图或生成式图片。
- **基础色**：取自 `web/src/styles/tokens.css` 的深海蓝、电光青蓝、冷白与暖纸体系；每城额外只使用 1 个强调色。
- **生成方式**：手工编写 SVG 路径，使用本机已安装的 Node.js + Sharp 0.34.5 直接从 SVG 分别栅格化为 1024 / 512 / 128 三档 PNG；未新增 npm 依赖。
- **画面规范**：1024×1024、低角度平视、主地标居中偏右、地平线约 65%、最多三层景深、右上柔光、无描边轮廓、极轻颗粒纹理。
- **安全区**：画面上缘 12% 与下缘 18% 保持低信息密度；图内无文字、数字、logo、水印、旗帜或可识别人物面孔。

## 快速预览

- 联系表（按城市拼音排序）：[`city-contact-sheet.png`](./city-contact-sheet.png)
- 64×64 实缩预览（128 档按浏览器方式缩小）：[`city-64-preview.png`](./city-64-preview.png)

## 接入规格

| 场景 | 使用文件 | 显示规格 |
| --- | --- | --- |
| 目的地列表与城市详情摘要 | `city-<slug>-128.png` | 64×64，1:1，圆角 12，`object-fit: contain` |
| 128px 以上的城市插画位 | `city-<slug>-512.png` / `city-<slug>-1024.png` | `<picture>` 的 512w / 1024w 响应式源 |
| 高清详情或分享预览 | `city-<slug>-512.png` / `city-<slug>-1024.png` | 按实际容器 2× 需求选择 |
| 矢量源文件 | `city-<slug>.svg` | 1024 viewBox，无嵌入位图 |

前端通过 `src/data/cityLogos.ts` 注册 14 城，`CityLogo.vue` 负责响应式取图与失败兜底。目的地板块已接入；首页热门目的地仍使用桂林、南宁、柳州实景照片，不替换为插画。插画为自带浅底图，同排不加描边；缺图或加载失败时显示 1:1 浅灰占位和城市中文首字。

## 落盘路径清单

目录：`web/src/assets/images/cities/`

| 城市 | slug | 1024 | 512 | 128 | SVG |
| --- | --- | --- | --- | --- | --- |
| 桂林 | `guilin` | `city-guilin-1024.png` | `city-guilin-512.png` | `city-guilin-128.png` | `city-guilin.svg` |
| 南宁 | `nanning` | `city-nanning-1024.png` | `city-nanning-512.png` | `city-nanning-128.png` | `city-nanning.svg` |
| 柳州 | `liuzhou` | `city-liuzhou-1024.png` | `city-liuzhou-512.png` | `city-liuzhou-128.png` | `city-liuzhou.svg` |
| 梧州 | `wuzhou` | `city-wuzhou-1024.png` | `city-wuzhou-512.png` | `city-wuzhou-128.png` | `city-wuzhou.svg` |
| 北海 | `beihai` | `city-beihai-1024.png` | `city-beihai-512.png` | `city-beihai-128.png` | `city-beihai.svg` |
| 防城港 | `fangchenggang` | `city-fangchenggang-1024.png` | `city-fangchenggang-512.png` | `city-fangchenggang-128.png` | `city-fangchenggang.svg` |
| 钦州 | `qinzhou` | `city-qinzhou-1024.png` | `city-qinzhou-512.png` | `city-qinzhou-128.png` | `city-qinzhou.svg` |
| 贵港 | `guigang` | `city-guigang-1024.png` | `city-guigang-512.png` | `city-guigang-128.png` | `city-guigang.svg` |
| 玉林 | `yulin` | `city-yulin-1024.png` | `city-yulin-512.png` | `city-yulin-128.png` | `city-yulin.svg` |
| 百色 | `baise` | `city-baise-1024.png` | `city-baise-512.png` | `city-baise-128.png` | `city-baise.svg` |
| 贺州 | `hezhou` | `city-hezhou-1024.png` | `city-hezhou-512.png` | `city-hezhou-128.png` | `city-hezhou.svg` |
| 河池 | `hechi` | `city-hechi-1024.png` | `city-hechi-512.png` | `city-hechi-128.png` | `city-hechi.svg` |
| 来宾 | `laibin` | `city-laibin-1024.png` | `city-laibin-512.png` | `city-laibin-128.png` | `city-laibin.svg` |
| 崇左 | `chongzuo` | `city-chongzuo-1024.png` | `city-chongzuo-512.png` | `city-chongzuo-128.png` | `city-chongzuo.svg` |

## 每城地标与 64px 可辨识特征

| 城市 | 使用地标 | 强调色 | 64×64 可辨识特征 |
| --- | --- | --- | --- |
| 桂林 | 漓江 S 形水带、喀斯特峰林、象鼻山、日月双塔 | 竹青 `#5D9C76` | 圆润峰林 + 水带 + 象鼻山弧线 |
| 南宁 | 青秀山山脊、邕江弯道、广西文化艺术中心三片弧形屋顶 | 木棉橙 `#F27A4A` | 三片弧形屋顶 |
| 柳州 | 柳江大回环、蟠龙山、洋紫荆花枝、工业烟囱剪影 | 紫荆粉 `#D98BB4` | 江湾 + 花枝 |
| 梧州 | 西江与桂江交汇、骑楼连续拱廊、龙母庙檐角 | 骑楼米黄 `#D7C29A` | 双江交汇 + 连续拱廊 |
| 北海 | 银滩长弧海岸、涠洲岛火山岩柱、老街骑楼一角 | 海盐蓝 `#78B9D6` | 长海岸线 + 岩柱 |
| 防城港 | 白浪滩缓浪、东兴口岸国门、江山半岛林带 | 珊瑚橙 `#EE8068` | 国门轮廓 + 平缓浪线 |
| 钦州 | 三娘湾白海豚、坭兴陶罐、渔港桅杆 | 陶土红 `#B9684F` | 跃起海豚 + 陶罐 |
| 贵港 | 荷塘大叶与荷花、桂平西山山门、平天山轮廓 | 荷粉 `#E5A2B7` | 大荷叶 + 荷花 |
| 玉林 | 云天文化城塔楼、大容山层叠山脊、都峤山洞岩 | 丹霞赭 `#C98255` | 多层塔楼 + 丹霞山脊 |
| 百色 | 右江河谷、起义纪念馆立面、乐业天坑椭圆 | 芒果金 `#E3B44E` | 天坑椭圆 + 河谷 |
| 贺州 | 黄姚古镇青瓦屋脊群、姑婆山雾带、玉石林尖石 | 青瓦灰绿 `#6F9188` | 成片屋脊 + 尖石 |
| 河池 | 红水河深切峡谷、巴马盘阳河曲流、长寿村吊脚楼 | 深潭蓝 `#2F6F9E` | 深切峡谷 + 曲流 |
| 来宾 | 金秀圣堂山尖峰、瑶寨木楼、红水河渡口 | 瑶绣红 `#C75348` | 尖峰群 + 瑶寨红檐 |
| 崇左 | 德天瀑布主瀑、明仕田园田畴、友谊关城门 | 瀑布青白 `#A9DEE2` | 宽幅多级瀑布 |

## 四语 alt 对照

SVG 内已写入不可见的 `<title>` / `<desc>` 元数据；以下文本可直接用于前端 `alt`。

| 城市 | 中文 | English | Tiếng Việt | ไทย |
| --- | --- | --- | --- | --- |
| 桂林 | 桂林：漓江 S 形水带、喀斯特峰林、象鼻山与日月双塔 | Guilin: S-shaped Li River, karst peaks, Elephant Trunk Hill and Sun–Moon Pagodas | Quilin: sông Lý uốn hình chữ S, núi đá vôi, núi Voi và chùa Nhật–Nguyệt | กิ่วลิน: แม่น้ำลี่โค้งรูปตัว S ภูเขาคาร์สต์ ภูเขาช้างงวง และหอ Nhật–Nguyệt |
| 南宁 | 南宁：青秀山山脊、邕江弯道与广西文化艺术中心弧形屋顶 | Nanning: Qingxiu Mountain ridge, Yongjiang bend and the curved roofs of Guangxi Cultural and Arts Centre | Nam Ninh: sườn núi Thanh Tú, khúc quanh sông Dung và mái vòm Trung tâm Văn hóa Nghệ thuật Quảng Tây | นานิง: สันภูเขาชิงซิ้ว แม่น้ำหย่งโค้ง และหลังคากลางของศูนย์วัฒนธรรมและศิลปะกว่างซี |
| 柳州 | 柳州：柳江大回环、蟠龙山、洋紫荆花枝与工业烟囱剪影 | Liuzhou: great Liujiang bend, Panlong Hill, bauhinia blossoms and distant industrial chimneys | Liễu Châu: khúc quanh lớn của sông Liễu, núi Panlong, cành hoa mai tứ quý và ống khói công nghiệp | หลิวโจว: แม่น้ำลิวเจียงโค้งขนาดใหญ่ ภูเขาพานหลง ดอกไม้และปล่องโรงงาน |
| 梧州 | 梧州：西江与桂江交汇、骑楼连续拱廊与龙母庙檐角 | Wuzhou: Xijiang–Guijiang confluence, continuous arcade façades and Longmu Temple eaves | Ngô Châu: giao lưu sông Tây và Quế, dãy nhà mái vòm và mái chùa Long Mẫu | อู่โจว: ปากแม่น้ำซีเชียงและกุ้ยเจียง ร้านค้าชานเมืองและหลังคาวัดหลงหม่อ |
| 北海 | 北海：银滩长弧海岸、涠洲岛火山岩柱与老街骑楼一角 | Beihai: long Silver Beach arc, Weizhou Island basalt columns and an Old Street arcade corner | Bắc Hải: bãi biển Bạc Ngân dài, cột đá bazan đảo Châu Châu và góc phố cổ mái vòm | เป่ย์ไห่: ชายหาดสีเงินแบบโค้งยาว หม้อดินบาซานเกาะเวย์โจว และร้านค้าชานเมืองเก่า |
| 防城港 | 防城港：白浪滩缓浪、东兴口岸国门轮廓与江山半岛林带 | Fangchenggang: gentle White Wave Beach surf, Dongxing border gate silhouette and Jiangshan Peninsula forest belt | Phòng Thành Cảng: sóng nhẹ bãi Bạch Lãng, cửa khẩu Đông Hưng và dải rừng bán đảo Giang Sơn | ฝางเฉิงกาง: คลื่นชายหาดไซน์หลาง ประตูท่าเรือต้งซิง และป่าสมุทรเจียงซาน |
| 钦州 | 钦州：三娘湾跃起白海豚、坭兴陶罐与渔港桅杆 | Qinzhou: leaping white dolphin in Sanniang Bay, Nixing clay pottery and fishing harbour masts | Khâm Châu: cá heo trắng nhảy ở vịnh Tam Nương, đồ gốm Nê Hưng và cột buồm cảng cá | ชิ้นโจว: โลมิงขาวที่อ่าวซานเนียง หม้อดินเผินเสิง และเสาค่ายเรือตกปลา |
| 贵港 | 贵港：荷塘大叶与荷花、桂平西山山门和平天山轮廓 | Guigang: broad lotus leaves and blossoms, Guiping Xishan mountain gate and Pingtian Mountain ridge | Quý Cảng: lá sen và hoa sen, cổng núi Tây Quế Bình và sườn núi Bình Thiên | กุยกาง: ใบบัวและดอกบัว ประตูภูเขาซีซานเมืองกุ้ยผิง และภูเขาพิงเทียน |
| 玉林 | 玉林：云天文化城塔楼、大容山层叠山脊与都峤山洞岩剪影 | Yulin: Yuntian Cultural City tower, layered Darong Mountain ridges and Duyao Mountain cave rocks | Ngọc Lâm: tháp Vân Thiên Văn hóa Thành, các dãy núi Đại Dung và đá hang núi Đô Nghiêu | ยู่หลิน: หออารยวัฒนธรรมยุนเทียน สันภูเขาต้าห Jung และโพรงหินเขาดูเหนียว |
| 百色 | 百色：右江河谷、起义纪念馆立面与乐业天坑俯视椭圆 | Baise: Youjiang river valley, uprising memorial hall façade and top-down Leye sinkhole oval | Bách Sắc: thung lũng sông Hữu Giang, mặt tiền kỷ niệm và hố sụt vực Lệ Nghiệp nhìn từ trên | ป่ายเซ่: หุบเขแม่น้ำอู่เจียง อาคารอนุสรณ์สถาน และโพรงถ้ำลีย่อิ่มมุมมองจากด้านบน |
| 贺州 | 贺州：黄姚古镇青瓦屋脊群、姑婆山雾带与玉石林尖石 | Hezhou: Huangyao Ancient Town tile-roof clusters, Gupo Mountain mist bands and sharp jade-forest rocks | Hạ Châu: quần thể mái ngói cổ trấn Hoàng Dao, dải sương núi Cô Bà và đá nhọn rừng ngọc | เห่อโจว: กลุ่มหลังคาหม้อเก่าเมืองหววงเย่า หมอกภูเขาคูโป และหินแหลมในป่ากับจิว |
| 河池 | 河池：红水河深切峡谷、巴马盘阳河曲流与长寿村吊脚楼 | Hechi: deep Hongshui River gorge, Bama Panyang River bend and stilt houses of a longevity village | Hà Trì: hẻm núi sâu sông Hồng Thủy, khúc quanh sông Bàn Dương và nhà sàn làng trường thọ | เห่อจื้อ: หุบเหวแม่น้ำฮงสุย ลำน้ำบานหยาง และบ้านสวนของหมู่บ้านอายุยาว |
| 来宾 | 来宾：金秀圣堂山尖峰、瑶寨木楼与红水河渡口 | Laibin: sharp Shengtang Mountain peaks in Jinxiu, Yao wooden houses and a Hongshui River ferry crossing | Lai Tân: đỉnh nhọn núi Thánh Đường Kim Tú, nhà gỗ Dao và bến đò sông Hồng Thủy | ไล่ปิน: ยอดเขาสิงแตงจินซีว บ้านไม้เย่า และท่าเรือข้ามแม่น้ำฮงสุย |
| 崇左 | 崇左：德天瀑布主瀑、明仕田园田畴曲线与友谊关城门剪影 | Chongzuo: main Detian waterfall, Mingshi pastoral field curves and Friendship Pass gate silhouette | Sùng Tả: thác Đức Thiên, đường cong ruộng Minh Sĩ và cổng Hữu Nghị Quan | ชงตัว: น้ำตกเต๋อเทียน เส้นทางนาสีหมิ่นสือ และประตูมิตรภาพ |

## 体积与校验

- 14 个 SVG 主文件，最大约 **4.0KB**，低于 60KB 限制。
- 42 个 PNG（14 城 × 3 档），最大约 **104.4KB**，低于 180KB 限制。
- 已校验：文件数量、1024/512/128 尺寸、SVG 无 `<text>` / `stroke` / `<image>` / 远程引用、强调色存在、无 `__ACCENT__` 占位符。
- 联系表：1200×1200；64px 预览表：1088×360。

## 缺口清单

1. **城市缺图：无。** 14 城均按 2–3 个地标完成绘制。
2. **非测绘复原**：东兴口岸、友谊关、起义纪念馆、云天文化城等建筑采用轮廓化艺术概括，不表示精确建筑尺寸或真实观景位置。
3. **跨区域意象组合**：百色天坑 + 右江 + 纪念馆、玉林塔楼 + 大容山 + 都峤山等为城市识别组合，不代表同一地点实景。
4. **接入已完成**：`/destinations` 的 14 城列表与 `/destinations/:city` 的城市摘要使用 64×64 插画；首页三张热门目的地卡仍保持实景。
5. **语言审校**：四语 alt 为可用初稿，尤其越南语、泰语地标译名建议上线前由母语审校确认。
