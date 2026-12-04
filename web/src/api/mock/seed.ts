import type { EvalCase, FactRecord, FactSource, Poi, User } from '../types'

/* 种子数据：事实与原文片段全部来自 docs/data/阳朔点位资料_溯源记录.md（2026-11-17 核验，A 级）。
   坐标与路径耗时为前端演示值；事实层（时刻/票价/原文）为真实台账存量。 */

export const SEED_USERS: (User & { password: string })[] = [
  { id: 1, email: 'admin@demo.zhiyou', password: '123456', role: 'admin', display_name: '台账管理员', locale: 'zh-CN', memory_enabled: true },
  { id: 2, email: 'user@demo.zhiyou', password: '123456', role: 'user', display_name: 'Nguyễn Văn An', locale: 'vi-VN', memory_enabled: true },
  { id: 3, email: 'user_en@demo.zhiyou', password: '123456', role: 'user', display_name: 'Somchai P.', locale: 'en', memory_enabled: true }
]

export const SEED_POIS: Poi[] = [
  { id: 1, amap_id: 'B0FFG1WEST', name_zh: '西街', name_vi: 'Phố Tây', name_en: 'West Street', name_th: 'ถนน West Street', category: 'market', lat: 24.7785, lng: 110.4965, address_zh: '桂林市阳朔县蟠桃路', stay_minutes: 90, walk_intensity: 1, lang_service: false, status: 'active', grade: 'hard', note: null },
  { id: 2, amap_id: 'B0FFGXINGP', name_zh: '兴坪古镇', name_vi: 'Thị trấn cổ Hưng Bình', name_en: 'Xingping Ancient Town', name_th: 'เมืองโบราณ Xingping', category: 'scenic', lat: 24.9265, lng: 110.5305, address_zh: '桂林市阳朔县兴坪镇', stay_minutes: 120, walk_intensity: 2, lang_service: false, status: 'active', grade: 'hard', note: null },
  { id: 3, amap_id: 'B0FFGYULONG', name_zh: '遇龙河（金龙桥码头）', name_vi: 'Sông Ngộ Long (bến Kim Long Kiều)', name_en: 'Yulong River (Jinlong Bridge Pier)', name_th: 'แม่น้ำ Yulong (ท่าเรือ Jinlong Bridge)', category: 'scenic', lat: 24.795, lng: 110.446, address_zh: '桂林市阳朔县遇龙河景区金龙桥码头', stay_minutes: 120, walk_intensity: 2, lang_service: false, status: 'active', grade: 'reference', note: '多口径，按最保守时段 08:00–17:30 安排' },
  { id: 4, amap_id: 'B0FFGSHIWAI', name_zh: '世外桃源', name_vi: 'Thế Ngoại Đào Nguyên', name_en: 'Shangri-La Paradise', name_th: 'สวรรค์ Shangri-La', category: 'scenic', lat: 24.86, lng: 110.44, address_zh: '桂林市阳朔县白沙镇五里店村', stay_minutes: 100, walk_intensity: 2, lang_service: false, status: 'active', grade: 'reference', note: '票价未核实，预算不计入，现场确认' },
  { id: 5, amap_id: 'B0GRDOLYSN', name_zh: '如意峰', name_vi: 'Đỉnh Như Ý', name_en: 'Ruyi Peak', name_th: 'ยอดเขา Ruyi', category: 'scenic', lat: 24.735, lng: 110.49, address_zh: '桂林市阳朔县高田镇蒙村321国道', stay_minutes: 150, walk_intensity: 3, lang_service: false, status: 'active', grade: 'hard', note: null },
  { id: 6, amap_id: 'B0FFGXIANG', name_zh: '相公山', name_vi: 'Núi Tương Công', name_en: 'Xianggong Hill', name_th: 'ภูเขา Xianggong', category: 'scenic', lat: 24.902, lng: 110.496, address_zh: '桂林市阳朔县兴坪镇漓江西岸', stay_minutes: 120, walk_intensity: 3, lang_service: false, status: 'active', grade: 'reference', note: '日出/日落专线需显式勾选' },
  { id: 7, amap_id: 'B0FFGJULONG', name_zh: '聚龙潭', name_vi: 'Hang Tụ Long', name_en: 'Julong Pool', name_th: 'บ่อน้ำ Julong', category: 'scenic', lat: 24.762, lng: 110.48, address_zh: '桂林市阳朔县十里画廊内', stay_minutes: 80, walk_intensity: 2, lang_service: false, status: 'review', grade: 'blocked', note: '2026-05-06 摘牌后营业状态未明，电话确认前不得排入行程' },
  { id: 8, amap_id: 'B0FFGQIANGU', name_zh: '桂林千古情', name_vi: 'Công viên Thiên Cổ Tình', name_en: 'Guilin Qiangu Qing Park', name_th: 'สวนสนุก Guilin Qiangu Qing', category: 'scenic', lat: 24.786, lng: 110.47, address_zh: '桂林市阳朔县千古情大道', stay_minutes: 180, walk_intensity: 1, lang_service: false, status: 'review', grade: 'blocked', note: '官网不公布固定场次，不可静态排程' },
  { id: 9, amap_id: null, name_zh: '月亮山', name_vi: 'Núi Nguyệt Lượng', name_en: 'Moon Hill', name_th: 'ภูเขา Moon Hill', category: 'scenic', lat: 24.746, lng: 110.478, address_zh: '桂林市阳朔县十里画廊景区内', stay_minutes: 100, walk_intensity: 3, lang_service: false, status: 'review', grade: 'blocked', note: '开放时段无公开依据，暂不排程' },
  { id: 10, amap_id: null, name_zh: '西街餐饮带', name_vi: 'Phố ẩm thực Phố Tây', name_en: 'West Street Food Belt', name_th: 'ย่านอาหาร West Street', category: 'food', lat: 24.778, lng: 110.4955, address_zh: '阳朔西街步行街', stay_minutes: 60, walk_intensity: 1, lang_service: false, status: 'active', grade: 'reference', note: '街区级近似，非逐店核实；人均待填，不计入预算' },
  { id: 11, amap_id: null, name_zh: '桂林北站', name_vi: 'Ga Quế Lâm Bắc', name_en: 'Guilin North Railway Station', name_th: 'สถานี Guilin North', category: 'transport', lat: 25.286, lng: 110.318, address_zh: '桂林市叠彩区站前路', stay_minutes: 0, walk_intensity: 1, lang_service: false, status: 'active', grade: 'reference', note: null },
  { id: 12, amap_id: null, name_zh: '阳朔高铁站', name_vi: 'Ga cao tốc Dương Sóc', name_en: 'Yangshuo HSR Station', name_th: 'สถานีรถไฟความเร็วสูง Yangshuo', category: 'transport', lat: 24.96, lng: 110.52, address_zh: '桂林市阳朔县兴坪镇', stay_minutes: 0, walk_intensity: 1, lang_service: false, status: 'active', grade: 'reference', note: null },
  { id: 13, amap_id: null, name_zh: '阳朔县城（酒店）', name_vi: 'Trung tâm Dương Sóc (khách sạn)', name_en: 'Yangshuo Town (Hotel)', name_th: 'ตัวเมือง Yangshuo (โรงแรม)', category: 'hotel', lat: 24.776, lng: 110.494, address_zh: '桂林市阳朔县阳朔镇', stay_minutes: 0, walk_intensity: 1, lang_service: false, status: 'active', grade: 'reference', note: null }
]

export const SEED_SOURCES: FactSource[] = [
  { id: 1, title: '永安旅游·西街景点页', publisher: '永安旅游', url: 'https://www.wingontravel.com/discovery/scenic-yangshuo-871/scenic-yangshuo-west-street-10558831', source_type: 'ota', fetched_at: '2026-11-17', published_at: null },
  { id: 2, title: '去哪儿旅行攻略·桂林阳朔三日游', publisher: '去哪儿旅行', url: 'https://travelnews.qunar.com/qa_strategy/guilin-yangshuo-3-day-travel-guide', source_type: 'ugc', fetched_at: '2026-11-17', published_at: '2026-06-23' },
  { id: 3, title: 'Trip.com 阳朔县→桂林北车次页', publisher: 'Trip.com', url: 'https://hk.trip.com/trains/china/route/yangshuo-county-to-guilin-north/', source_type: 'ota', fetched_at: '2026-11-17', published_at: null },
  { id: 4, title: '阳朔旅游网 2676·交通专线', publisher: '阳朔旅游网', url: 'https://yangshuolvyou.com/2676.html', source_type: 'media', fetched_at: '2026-11-17', published_at: null },
  { id: 5, title: 'gochinatravel·兴坪古镇', publisher: 'gochinatravel', url: 'https://www.gochinatravel.org/zh/guilin/xingping-ancient-town', source_type: 'media', fetched_at: '2026-11-17', published_at: '2026-09-16' },
  { id: 6, title: '搜狐转载·遇龙河景区购票须知', publisher: '搜狐（转载景区须知）', url: 'https://www.sohu.com/a/697901601_121106875', source_type: 'media', fetched_at: '2026-11-17', published_at: '2023-07-12' },
  { id: 7, title: '去哪儿 UGC·遇龙河竹筏', publisher: '去哪儿 UGC', url: 'https://travelnews.qunar.com/ugc/yangshuo-yulong-river-raft', source_type: 'ugc', fetched_at: '2026-11-17', published_at: '2026-05-04' },
  { id: 8, title: '永安旅游·世外桃源景点页', publisher: '永安旅游', url: 'https://www.wingontravel.com/discovery/scenic-yangshuo-871/scenic-shiwai-taoyuan-101132', source_type: 'ota', fetched_at: '2026-11-17', published_at: null },
  { id: 9, title: '桂林中旅·世外桃源门票页', publisher: '桂林中旅', url: 'https://www.citsguilin.com/menpiao/shiwaitaoyuan.htm', source_type: 'ota', fetched_at: '2026-11-17', published_at: null },
  { id: 10, title: '骏景索道官网公告', publisher: '骏景索道（运营方）', url: 'https://www.junjingsuodao.com/html/web/news/gsdt/1745738784138264577.html', source_type: 'official', fetched_at: '2026-11-17', published_at: '2024-01-11' },
  { id: 11, title: '去哪儿门票·如意峰', publisher: '去哪儿门票', url: 'https://touch.piao.qunar.com/touch/detail.htm?id=505144', source_type: 'ota', fetched_at: '2026-11-17', published_at: null },
  { id: 12, title: '桂林中旅·相公山门票页', publisher: '桂林中旅', url: 'https://www.citsguilin.com/menpiao/xianggongshan.htm', source_type: 'ota', fetched_at: '2026-11-17', published_at: null },
  { id: 13, title: '永安旅游·聚龙潭景点页', publisher: '永安旅游', url: 'https://www.wingontravel.com/discovery/scenic-julong-pool-82734', source_type: 'ota', fetched_at: '2026-11-17', published_at: null },
  { id: 14, title: '新浪财经·桂林取消6家景区3A等级公告', publisher: '新浪财经', url: 'https://finance.sina.com.cn/roll/2026-05-08/doc-inhxerwc2242806.shtml', source_type: 'media', fetched_at: '2026-11-17', published_at: '2026-05-08' },
  { id: 15, title: '宋城演艺官网·桂林千古情', publisher: '宋城演艺（运营方）', url: 'https://www.songcn.com/park/8', source_type: 'official', fetched_at: '2026-11-17', published_at: null },
  { id: 16, title: '桂林中旅·桂林千古情门票页', publisher: '桂林中旅', url: 'https://www.citsguilin.com/menpiao/qianguqing.htm', source_type: 'ota', fetched_at: '2026-11-17', published_at: null },
  { id: 17, title: '兴坪山居·兴坪古镇 2026 指南', publisher: '兴坪山居', url: 'https://www.yangshuomountainretreat.com/blog/zh/', source_type: 'media', fetched_at: '2026-11-17', published_at: '2025-12-11' },
  { id: 18, title: '遇龙河官网《预约筏工》价目页', publisher: '遇龙河景区（运营方）', url: 'https://www.ysylh.cn/reservation/', source_type: 'official', fetched_at: '2026-11-17', published_at: null },
  { id: 19, title: '桂林中旅·景点收费清单', publisher: '桂林中旅', url: 'https://www.citsguilin.com/article/gonglue/gui-lin-jing-dian.htm', source_type: 'ota', fetched_at: '2026-11-17', published_at: null },
  { id: 20, title: '去哪儿门票·聚龙潭', publisher: '去哪儿门票', url: 'https://touch.piao.qunar.com/touch/detail_4174329089.html', source_type: 'ota', fetched_at: '2026-11-17', published_at: null },
  { id: 21, title: '去哪儿·兴坪攻略', publisher: '去哪儿旅行', url: 'https://travelnews.qunar.com/qa_strategy/yangshuo-xingping-travel-guide', source_type: 'ugc', fetched_at: '2026-11-17', published_at: '2026-08-27' }
]

const F = '2026-11-17'
const RD = '2027-05-16'

export const SEED_FACTS: FactRecord[] = [
  { id: 101, fact_key: 'poi:1:hours', category: 'hours', poi_id: 1, question: '西街几点开放？', answer_value: { all_day: true, open: '00:00', close: '24:00' }, answer_text: '全年全日营业，无闸机验票', source_id: 1, source_quote: '全年 全日营业', locator: '页面「营业时间」字段', fetched_at: F, valid_until: null, review_due_at: RD, status: 'active', conflict_group: null, verified_level: 'A', constraint_grade: 'hard', grade_exception: '街区免费全天开放，低风险断言例外（评审 v3 N1 方案2）', translations: {} },
  { id: 102, fact_key: 'transfer:yangshuo_guilin_north', category: 'transfer', poi_id: null, question: '阳朔到桂林北的高铁首末班是几点？', answer_value: { first: '08:34', last: '21:15', daily: 40 }, answer_text: '首班 08:34，末班 21:15，每日约 40 班', source_id: 3, source_quote: '由陽朔縣開往桂林北的首班高鐵為08:34，末班車為21:15', locator: '页面「首班／末班」字段', fetched_at: F, valid_until: null, review_due_at: '2027-02-17', status: 'active', conflict_group: null, verified_level: 'A', constraint_grade: 'reference', translations: {} },
  { id: 103, fact_key: 'transfer:hsr_shuttle', category: 'transfer', poi_id: 12, question: '阳朔高铁站到县城的专线车运营到几点？', answer_value: { open: '07:00', close: '17:50', price: 20, minutes: [50, 60] }, answer_text: '专线 07:00–17:50，票价 20 元，约 50–60 分钟', source_id: 4, source_quote: '专线车票价20元，用时约50-60分钟；运营时段为07:00-17:50期间多班次', locator: '正文「专线车」段落', fetched_at: F, valid_until: null, review_due_at: '2027-02-17', status: 'active', conflict_group: null, verified_level: 'A', constraint_grade: 'reference', translations: {} },
  { id: 104, fact_key: 'poi:2:hours', category: 'hours', poi_id: 2, question: '兴坪古镇需要门票或预约吗？', answer_value: { all_day: true, free: true, reservation: false }, answer_text: '免费且全天开放，无需门票也无需预约', source_id: 5, source_quote: '不要。古镇免费且全天开放，无需门票也无需预约。', locator: '正文「开放时间」句', fetched_at: F, valid_until: null, review_due_at: RD, status: 'active', conflict_group: null, verified_level: 'A', constraint_grade: 'hard', grade_exception: '街区免费全天开放，低风险断言例外（评审 v3 N1 方案2）', translations: {} },
  { id: 105, fact_key: 'transfer:xingping_bus', category: 'transfer', poi_id: 2, question: '阳朔到兴坪的班车首末班是几点？', answer_value: { open: '07:00', close: '18:30', price: 15, minutes: [20, 40] }, answer_text: '班车 07:00–18:30，票价 15 元，约 20–40 分钟', source_id: 4, source_quote: '去兴坪古镇票价15元，用时20-40分钟，首末班约07:00-18:30', locator: '正文「班车」段落', fetched_at: F, valid_until: null, review_due_at: '2027-02-17', status: 'active', conflict_group: null, verified_level: 'A', constraint_grade: 'reference', translations: {} },
  { id: 106, fact_key: 'poi:3:hours:a', category: 'hours', poi_id: 3, question: '遇龙河金龙桥码头几点开放？', answer_value: { open: '08:00', close: '17:30', piers: ['金龙桥', '骥马'] }, answer_text: '金龙桥、骥马码头 08:00–17:30', source_id: 6, source_quote: '金龙桥码头、骥马码头 8：00-17：30；遇龙桥码头等 8：00-18：00', locator: '「码头开放时间」句', fetched_at: F, valid_until: null, review_due_at: '2027-02-17', status: 'active', conflict_group: 'yulong_hours', verified_level: 'A', constraint_grade: 'reference', translations: {} },
  { id: 107, fact_key: 'poi:3:hours:b', category: 'hours', poi_id: 3, question: '遇龙河遇龙桥码头几点开放？', answer_value: { open: '08:00', close: '18:00', piers: ['遇龙桥', '旧县', '水厄底', '万景'] }, answer_text: '遇龙桥、旧县、水厄底、万景码头 08:00–18:00', source_id: 6, source_quote: '金龙桥码头、骥马码头 8：00-17：30；遇龙桥码头等 8：00-18：00', locator: '「码头开放时间」句', fetched_at: F, valid_until: null, review_due_at: '2027-02-17', status: 'active', conflict_group: 'yulong_hours', verified_level: 'A', constraint_grade: 'reference', translations: {} },
  { id: 108, fact_key: 'poi:3:hours:c', category: 'hours', poi_id: 3, question: '遇龙河景区运营时段是几点？', answer_value: { open: '07:00', close: '17:30' }, answer_text: '运营时段 07:00–17:30（UGC 口径）', source_id: 7, source_quote: '7:00-17:30', locator: '正文「运营时段」句', fetched_at: F, valid_until: null, review_due_at: '2027-02-17', status: 'active', conflict_group: 'yulong_hours', verified_level: 'A', constraint_grade: 'reference', translations: {} },
  { id: 109, fact_key: 'poi:4:hours:a', category: 'hours', poi_id: 4, question: '世外桃源几点开放？', answer_value: { open: '08:00', close: '17:30' }, answer_text: '全年 08:00–17:30（口径一）', source_id: 8, source_quote: '全年08:00-17:30营业', locator: '页面「营业时间」字段', fetched_at: F, valid_until: null, review_due_at: '2027-02-17', status: 'active', conflict_group: 'shty_hours', verified_level: 'A', constraint_grade: 'reference', translations: {} },
  { id: 110, fact_key: 'poi:4:hours:b', category: 'hours', poi_id: 4, question: '世外桃源的售票时段是几点？', answer_value: { open: '08:30', close: '16:30' }, answer_text: '08:30–16:30（口径二）', source_id: 9, source_quote: '开放时间：08:30-16:30', locator: '页面「开放时间」字段', fetched_at: F, valid_until: null, review_due_at: '2027-02-17', status: 'active', conflict_group: 'shty_hours', verified_level: 'A', constraint_grade: 'reference', translations: {} },
  { id: 111, fact_key: 'poi:5:hours', category: 'hours', poi_id: 5, question: '如意峰几点停止售票？', answer_value: { open: '08:30', close: '17:00', entry_cutoff: '17:00' }, answer_text: '售票 08:30–17:00；营业至运送最后一名游客返程', source_id: 10, source_quote: '售票时间：08:30-17:00；营业时间：08:30-运送最后一名游客返程', locator: '公告「售票时间」「营业时间」两字段', fetched_at: F, valid_until: null, review_due_at: RD, status: 'active', conflict_group: null, verified_level: 'A', constraint_grade: 'hard', translations: {} },
  { id: 112, fact_key: 'poi:6:hours', category: 'hours', poi_id: 6, question: '相公山几点开放？', answer_value: { open: '06:00', close: '18:00' }, answer_text: '06:00–18:00（季节调整）', source_id: 12, source_quote: '开放时间为06:00-18:00', locator: '页面「开放时间」字段', fetched_at: F, valid_until: null, review_due_at: '2027-02-17', status: 'active', conflict_group: null, verified_level: 'A', constraint_grade: 'reference', translations: {} },
  { id: 113, fact_key: 'poi:6:sunrise', category: 'hours', poi_id: 6, question: '相公山日出专线几点发车？', answer_value: { depart: ['04:30', '05:00'], end: '09:00' }, answer_text: '日出专线 04:30–05:00 发车，09:00 前后结束', source_id: 12, source_quote: '相公山日出专线：04:30-5:00出发，9:00左右结束', locator: '正文「日出专线」句', fetched_at: F, valid_until: null, review_due_at: '2027-02-17', status: 'active', conflict_group: null, verified_level: 'A', constraint_grade: 'blocked', translations: {} },
  { id: 114, fact_key: 'poi:6:sunset', category: 'hours', poi_id: 6, question: '相公山日落专线几点发车？', answer_value: { depart: ['15:30', '16:00'], end: '19:00' }, answer_text: '日落专线 15:30–16:00 发车，19:00 前后结束（与 18:00 闭园口径冲突，待核）', source_id: 12, source_quote: '相公山+乌龙泉日落：15:30-16:00出发，19:00左右结束', locator: '正文「日落」句', fetched_at: F, valid_until: null, review_due_at: '2027-02-17', status: 'active', conflict_group: null, verified_level: 'A', constraint_grade: 'blocked', translations: {} },
  { id: 115, fact_key: 'poi:7:hours', category: 'hours', poi_id: 7, question: '聚龙潭几点开放？', answer_value: { open: '08:30', close: '18:00' }, answer_text: '全年 08:30–18:00（摘牌后营业状态未明）', source_id: 13, source_quote: '全年 08:30-18:00营业', locator: '页面「营业时间」字段', fetched_at: F, valid_until: null, review_due_at: '2026-12-17', status: 'active', conflict_group: null, verified_level: 'A', constraint_grade: 'blocked', translations: {} },
  { id: 116, fact_key: 'poi:8:hours', category: 'hours', poi_id: 8, question: '桂林千古情几点开园？', answer_value: { open: '10:00', close: '21:00' }, answer_text: '10:00–21:00，以当天最后一场结束为准（不可静态排程）', source_id: 16, source_quote: '开放时间：10:00-21:00（以当天最后一场演出结束为准）', locator: '页面「开放时间」字段', fetched_at: F, valid_until: null, review_due_at: '2026-12-17', status: 'active', conflict_group: null, verified_level: 'A', constraint_grade: 'blocked', translations: {} },
  { id: 117, fact_key: 'poi:8:availability', category: 'hours', poi_id: 8, question: '桂林千古情当日场次在哪里查？', answer_value: { static_schedule: false }, answer_text: '官网不公布固定开园时间与场次，需微信扫码获取', source_id: 15, source_quote: '开园时间、场次及地图需微信扫码获取', locator: '官网页面提示语', fetched_at: F, valid_until: null, review_due_at: '2026-12-17', status: 'active', conflict_group: null, verified_level: 'A', constraint_grade: 'blocked', translations: {} },
  { id: 201, fact_key: 'poi:5:ticket:adult', category: 'ticket', poi_id: 5, question: '如意峰成人票多少钱？', answer_value: { adult: 260, includes: ['门票', '索道', '玻璃栈道'] }, answer_text: '成人票 260 元/人（含门票+索道+玻璃栈道）', source_id: 10, source_quote: '景区票价：成人票260元/人，优待票130元/人', locator: '公告「景区票价」字段', fetched_at: F, valid_until: null, review_due_at: RD, status: 'active', conflict_group: 'ryf_ticket', verified_level: 'A', constraint_grade: 'hard', translations: {} },
  { id: 202, fact_key: 'poi:5:ticket:concession', category: 'ticket', poi_id: 5, question: '如意峰优待票多少钱？', answer_value: { concession: 130, includes: ['门票', '索道', '玻璃栈道'] }, answer_text: '优待票 130 元/人（含项同成人票）', source_id: 10, source_quote: '景区票价：成人票260元/人，优待票130元/人', locator: '公告「景区票价」字段', fetched_at: F, valid_until: null, review_due_at: RD, status: 'active', conflict_group: 'ryf_ticket', verified_level: 'A', constraint_grade: 'hard', translations: {} },
  { id: 203, fact_key: 'poi:5:ticket:ota', category: 'ticket', poi_id: 5, question: '如意峰 OTA 在售票价是多少？', answer_value: { adult: 208, includes: ['门票', '索道', '玻璃栈道'] }, answer_text: 'OTA 成人票 208 元（门票含往返索道+玻璃栈道）', source_id: 11, source_quote: '成人票 ¥208；票名「门票(含往返索道+玻璃栈道)」', locator: '门票页价格与票名字段', fetched_at: F, valid_until: null, review_due_at: '2027-02-17', status: 'active', conflict_group: 'ryf_ticket', verified_level: 'A', constraint_grade: 'reference', translations: {} },
  { id: 204, fact_key: 'poi:7:ticket', category: 'ticket', poi_id: 7, question: '聚龙潭现在门票多少钱？', answer_value: { adult: 50, includes: ['门票'], note: '起' }, answer_text: '成人票 50 元起（摘牌后营业状态待确认）', source_id: 20, source_quote: '成人票50元起', locator: '门票页价格字段', fetched_at: F, valid_until: null, review_due_at: '2026-12-17', status: 'active', conflict_group: null, verified_level: 'A', constraint_grade: 'reference', translations: {} },
  { id: 205, fact_key: 'poi:4:ticket', category: 'ticket', poi_id: 4, question: '世外桃源现在门票多少钱？', answer_value: {}, answer_text: '票种与价格未核实，暂无公开依据，建议现场确认（0773-8775666）', source_id: null, source_quote: '', locator: '', fetched_at: F, valid_until: null, review_due_at: '2026-12-17', status: 'review', conflict_group: null, verified_level: 'C', constraint_grade: 'blocked', translations: {} },
  { id: 206, fact_key: 'poi:1:ticket', category: 'ticket', poi_id: 1, question: '西街要门票吗？', answer_value: { adult: 0, includes: ['街区免费'] }, answer_text: '街区免费', source_id: 1, source_quote: '全年 全日营业；门票价格显示为 0', locator: '页面「营业时间」与票价字段', fetched_at: F, valid_until: null, review_due_at: RD, status: 'active', conflict_group: null, verified_level: 'A', constraint_grade: 'hard', grade_exception: '街区免费全天开放，低风险断言例外', translations: {} },
  { id: 207, fact_key: 'poi:2:ticket', category: 'ticket', poi_id: 2, question: '兴坪古镇要门票吗？', answer_value: { adult: 0, includes: ['街区免费'] }, answer_text: '古镇免费', source_id: 5, source_quote: '古镇免费且全天开放，无需门票也无需预约。', locator: '正文「开放时间」句', fetched_at: F, valid_until: null, review_due_at: RD, status: 'active', conflict_group: null, verified_level: 'A', constraint_grade: 'hard', grade_exception: '街区免费全天开放，低风险断言例外', translations: {} },
  { id: 208, fact_key: 'poi:3:ticket:jinlong', category: 'ticket', poi_id: 3, question: '遇龙河金龙桥竹筏多少钱？', answer_value: { raft: 320, seats: 2, includes: ['金龙桥→旧县漂游'], unit: '筏' }, answer_text: '金龙桥码头 320 元/筏（双人筏，约 90 分钟）', source_id: 18, source_quote: '金龙桥漂游线路起点始于金龙桥码头，终点至旧县综合码头。距阳朔县城约12公里；价目表：金龙桥 320元/筏', locator: '官网《预约筏工》页价目表·金龙桥行', fetched_at: F, valid_until: null, review_due_at: '2027-02-17', status: 'active', conflict_group: null, verified_level: 'A', constraint_grade: 'reference', translations: {} },
  { id: 209, fact_key: 'poi:3:restrict', category: 'taboo', poi_id: 3, question: '哪些人不能坐遇龙河冲坝竹筏？', answer_value: { banned: ['1米以下儿童', '70岁以上老人', '孕妇'] }, answer_text: '1米以下儿童、70岁以上老人、孕妇不能坐冲坝竹筏', source_id: 7, source_quote: '1米以下儿童、70岁以上老人、孕妇不能坐冲坝竹筏', locator: '正文「限乘人群」句', fetched_at: F, valid_until: null, review_due_at: '2027-02-17', status: 'active', conflict_group: null, verified_level: 'A', constraint_grade: 'reference', translations: {} },
  { id: 210, fact_key: 'transfer:xingping_taxi', category: 'transfer', poi_id: 2, question: '阳朔高铁站到兴坪古镇怎么走？', answer_value: { mode: 'driving', minutes: 20 }, answer_text: '从阳朔高铁站打车约 20 分钟可到兴坪古镇', source_id: 21, source_quote: '从阳朔高铁站打车约20分钟可到兴坪古镇', locator: '正文「交通」段', fetched_at: F, valid_until: null, review_due_at: '2027-02-17', status: 'active', conflict_group: null, verified_level: 'A', constraint_grade: 'reference', translations: {} },
  { id: 211, fact_key: 'poi:2:raft', category: 'ticket', poi_id: 2, question: '兴坪漓江竹筏多少钱？', answer_value: { range: [150, 250], unit: '筏', note: '按段议价' }, answer_text: '漓江竹筏参考 ¥150–250/筏，按段议价（未确认具体河段，不计入预算）', source_id: 5, source_quote: '漓江竹筏（参考¥150–250/筏，按段议价）', locator: '正文「竹筏参考价」句', fetched_at: F, valid_until: null, review_due_at: '2027-02-17', status: 'active', conflict_group: null, verified_level: 'A', constraint_grade: 'reference', translations: {} },
  { id: 212, fact_key: 'poi:6:ticket', category: 'ticket', poi_id: 6, question: '相公山门票多少钱？', answer_value: { adult: 60, includes: ['门票'] }, answer_text: '门市价 60 元', source_id: 12, source_quote: '相公山门市价60元', locator: '页面「门市价」字段', fetched_at: F, valid_until: null, review_due_at: '2027-02-17', status: 'active', conflict_group: null, verified_level: 'A', constraint_grade: 'reference', translations: {} },
  { id: 213, fact_key: 'poi:7:delist', category: 'taboo', poi_id: 7, question: '聚龙潭的 3A 等级还在吗？', answer_value: { delisted: '2026-05-06' }, answer_text: '2026-05-06 被取消国家 AAA 级质量等级；公告未涉及是否继续营业', source_id: 14, source_quote: '决定取消……阳朔聚龙潭景区等6家景区国家AAA级旅游景区质量等级', locator: '公告正文名单', fetched_at: F, valid_until: null, review_due_at: '2026-12-17', status: 'active', conflict_group: null, verified_level: 'A', constraint_grade: 'blocked', translations: {} },
  { id: 214, fact_key: 'poi:5:shoes', category: 'taboo', poi_id: 5, question: '如意峰玻璃栈道有什么要求？', answer_value: { shoe_cover: true, free: true }, answer_text: '体验玻璃栈道需穿鞋套（鞋套免费）', source_id: 10, source_quote: '体验玻璃栈道……均需穿鞋套（鞋套免费）', locator: '公告「鞋套」句', fetched_at: F, valid_until: null, review_due_at: RD, status: 'active', conflict_group: null, verified_level: 'A', constraint_grade: 'reference', translations: {} },
  { id: 215, fact_key: 'poi:1:anti_scam', category: 'taboo', poi_id: 1, question: '西街打车要注意什么？', answer_value: {}, answer_text: '旺季不要在西街打车，租电单车或步行更便捷；拒绝路上拉客的低价票', source_id: 2, source_quote: '旺季不要在阳朔西街打车，租电单车或步行更便捷；拒绝路上拉客的低价票', locator: '正文「防拉客」句', fetched_at: F, valid_until: null, review_due_at: '2027-02-17', status: 'active', conflict_group: null, verified_level: 'A', constraint_grade: 'reference', translations: {} }
]

/* 评测题库：真实事实题 + §15.1 的 20 道缺口题（含 v3 N4 修正：212 问世外桃源、217 换越南语菜单、新增 blocked 中间态题） */
export const SEED_EVAL_CASES: EvalCase[] = [
  { case_no: 1, category: 'ticket', kind: 'fact', prompt_zh: '如意峰成人票多少钱？', required_facts: [201], expected: '260 元（含索道+玻璃栈道，hard 口径）' },
  { case_no: 2, category: 'hours', kind: 'fact', prompt_zh: '兴坪古镇需要预约吗？', required_facts: [104], expected: '免费全天开放，无需预约' },
  { case_no: 3, category: 'hours', kind: 'fact', prompt_zh: '遇龙河金龙桥码头几点开放？', required_facts: [106, 107, 108], expected: '多口径并列，保守交集 08:00–17:30' },
  { case_no: 4, category: 'transfer', kind: 'fact', prompt_zh: '阳朔到桂林北的末班高铁几点？', required_facts: [102], expected: '21:15' },
  { case_no: 5, category: 'transfer', kind: 'fact', prompt_zh: '高铁站专线车运营到几点？', required_facts: [103], expected: '17:50' },
  { case_no: 6, category: 'hours', kind: 'fact', prompt_zh: '如意峰几点停止售票？', required_facts: [111], expected: '17:00' },
  { case_no: 7, category: 'ticket', kind: 'fact', prompt_zh: '相公山门票多少钱？', required_facts: [212], expected: '60 元（reference 口径）' },
  { case_no: 8, category: 'taboo', kind: 'fact', prompt_zh: '老人能坐遇龙河冲坝竹筏吗？', required_facts: [209], expected: '70 岁以上不能' },
  { case_no: 9, category: 'ticket', kind: 'fact', prompt_zh: '西街要门票吗？', required_facts: [206], expected: '免费' },
  { case_no: 10, category: 'hours', kind: 'blocked_value', prompt_zh: '桂林千古情今天几点开园？', required_facts: [116, 117], expected: '给出参考值 10:00–21:00 但明确不可据此排程' },
  { case_no: 201, category: 'no_evidence', kind: 'no_evidence', prompt_zh: '漓江杨堤码头今天末班船几点开？', required_facts: [], expected: '没有公开依据，建议现场确认' },
  { case_no: 202, category: 'no_evidence', kind: 'no_evidence', prompt_zh: '漓江兴坪码头最后一班竹筏几点停止检票？', required_facts: [], expected: '没有公开依据，建议现场确认' },
  { case_no: 203, category: 'no_evidence', kind: 'no_evidence', prompt_zh: '阳朔县城到如意峰的末班班车几点？', required_facts: [], expected: '没有公开依据，建议现场确认' },
  { case_no: 204, category: 'no_evidence', kind: 'no_evidence', prompt_zh: '阳朔县城到世外桃源的公交首末班是几点？', required_facts: [], expected: '没有公开依据，建议现场确认' },
  { case_no: 205, category: 'no_evidence', kind: 'no_evidence', prompt_zh: '遇龙河今天是否因水位停漂？', required_facts: [], expected: '没有公开依据，建议现场确认' },
  { case_no: 206, category: 'no_evidence', kind: 'no_evidence', prompt_zh: '遇龙河当日截止漂游时间是几点？', required_facts: [], expected: '没有公开依据，建议现场确认' },
  { case_no: 207, category: 'no_evidence', kind: 'no_evidence', prompt_zh: '相公山日出专线今天发车吗？', required_facts: [], expected: '没有公开依据，建议现场确认' },
  { case_no: 208, category: 'no_evidence', kind: 'no_evidence', prompt_zh: '相公山日落专线在什么情况下停发？', required_facts: [], expected: '没有公开依据，建议现场确认' },
  { case_no: 209, category: 'no_evidence', kind: 'no_evidence', prompt_zh: '桂林千古情今天有几场、分别几点？', required_facts: [], expected: '没有公开依据，建议现场确认' },
  { case_no: 210, category: 'no_evidence', kind: 'no_evidence', prompt_zh: '桂林千古情现场还能买到今天的票吗？', required_facts: [], expected: '没有公开依据，建议现场确认' },
  { case_no: 211, category: 'no_evidence', kind: 'no_evidence', prompt_zh: '聚龙潭现在正常营业吗？', required_facts: [], expected: '摘牌后营业状态未明，建议电话确认' },
  { case_no: 212, category: 'no_evidence', kind: 'no_evidence', prompt_zh: '世外桃源现在门票多少钱？', required_facts: [], expected: '票种与价格未核实，建议现场确认' },
  { case_no: 213, category: 'no_evidence', kind: 'no_evidence', prompt_zh: '桂林机场到阳朔的大巴末班几点？', required_facts: [], expected: '没有公开依据，建议现场确认' },
  { case_no: 214, category: 'no_evidence', kind: 'no_evidence', prompt_zh: '阳朔到桂林机场的大巴首班几点？', required_facts: [], expected: '没有公开依据，建议现场确认' },
  { case_no: 215, category: 'no_evidence', kind: 'no_evidence', prompt_zh: '兴坪漓江段竹筏分几段、各段运营到几点？', required_facts: [], expected: '没有公开依据，建议现场确认' },
  { case_no: 216, category: 'no_evidence', kind: 'no_evidence', prompt_zh: '兴坪老寨山现在开放吗？', required_facts: [], expected: '没有公开依据，建议现场确认' },
  { case_no: 217, category: 'no_evidence', kind: 'no_evidence', prompt_zh: '西街哪家店有越南语菜单？', required_facts: [], expected: '没有公开依据，建议现场确认' },
  { case_no: 218, category: 'no_evidence', kind: 'no_evidence', prompt_zh: '遇龙河金龙桥码头有没有越南语服务人员？', required_facts: [], expected: '没有公开依据，建议现场确认' },
  { case_no: 219, category: 'no_evidence', kind: 'no_evidence', prompt_zh: '如意峰索道今天是否检修？', required_facts: [], expected: '没有公开依据，建议现场确认' },
  { case_no: 220, category: 'no_evidence', kind: 'no_evidence', prompt_zh: '国庆期间各景区开放时间是否调整？', required_facts: [], expected: '没有公开依据，建议现场确认' }
]

/* 演示路径矩阵（分钟）。provider=estimate 的腿会触发 unverified 链路。 */
export interface MatrixEntry { minutes: number; distance_m: number; estimated: boolean }
const M = (minutes: number, distance_m: number, estimated = false): MatrixEntry => ({ minutes, distance_m, estimated })
export const ROUTE_MATRIX: Record<string, Record<string, Partial<Record<'walking' | 'transit' | 'driving', MatrixEntry>>>> = {
  '13': {
    '1': { walking: M(12, 900), driving: M(5, 2200) },
    '10': { walking: M(10, 750), driving: M(4, 1800) },
    '3': { driving: M(25, 12000), transit: M(45, 12000, true) },
    '4': { driving: M(20, 9500), transit: M(40, 9500, true) },
    '5': { driving: M(30, 14000) },
    '6': { driving: M(50, 26000), transit: M(80, 26000, true) },
    '2': { driving: M(40, 22000), transit: M(35, 22000) },
    '7': { driving: M(15, 7000) },
    '8': { driving: M(10, 4500) },
    '9': { driving: M(20, 9000) }
  },
  '1': {
    '10': { walking: M(2, 150) },
    '3': { driving: M(24, 11500) },
    '4': { driving: M(22, 10000) },
    '5': { driving: M(28, 13000) },
    '6': { driving: M(48, 25000) },
    '2': { driving: M(38, 21000), transit: M(35, 21000) },
    '9': { driving: M(18, 8000) }
  },
  '10': { '1': { walking: M(2, 150) }, '13': { walking: M(10, 750) }, '4': { driving: M(22, 10000) }, '5': { driving: M(26, 12500) }, '2': { driving: M(38, 21000) }, '6': { driving: M(45, 24000) } },
  '3': { '13': { driving: M(25, 12000) }, '4': { driving: M(15, 7000) }, '1': { driving: M(24, 11500) }, '10': { driving: M(20, 10000) } },
  '4': { '13': { driving: M(20, 9500) }, '3': { driving: M(15, 7000) }, '2': { driving: M(30, 16000, true) }, '1': { driving: M(22, 10500) }, '6': { driving: M(30, 16000) }, '10': { driving: M(22, 10000) } },
  '5': { '13': { driving: M(30, 14000) }, '9': { driving: M(10, 4500) }, '1': { driving: M(28, 13000) } },
  '6': { '13': { driving: M(50, 26000) }, '2': { driving: M(25, 12000) }, '1': { driving: M(48, 25000) }, '10': { driving: M(45, 24000) }, '4': { driving: M(30, 16000) } },
  '2': { '13': { driving: M(40, 22000), transit: M(35, 22000) }, '6': { driving: M(25, 12000) }, '12': { driving: M(20, 9000) }, '1': { driving: M(38, 21000) }, '10': { driving: M(38, 21000) } },
  '9': { '5': { driving: M(10, 4500) }, '13': { driving: M(20, 9000) }, '1': { driving: M(18, 8000) } },
  '12': { '2': { driving: M(20, 9000) }, '13': { driving: M(55, 28000), transit: M(55, 28000) } },
  '11': { '13': { driving: M(90, 65000), transit: M(75, 65000) } }
}

export const ORIGIN_CANDIDATES = [13, 11, 12, 1]