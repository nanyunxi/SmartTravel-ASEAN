<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

const { locale } = useI18n()
const contentLocale = computed(() => locale.value)

type NewsItem = {
  id: string
  title: string
  source: string
  time: string
  image: string
  accent: string
}

const items: Record<string, NewsItem[]> = {
  'zh-CN': [
    { id: 'guilin-rain', title: '桂林漓江：烟雨山水迎来最佳观赏期', source: '桂林日报', time: '2 小时前', image: '漓江', accent: 'jade' },
    { id: 'yangshuo-route', title: '阳朔更新骑行路线，遇龙河沿岸新增三处休憩点', source: '阳朔发布', time: '4 小时前', image: '骑行', accent: 'gold' },
    { id: 'train-ticket', title: '桂林北站增开周末方向列车，购票提醒请收好', source: '南宁铁路', time: '6 小时前', image: '铁路', accent: 'blue' },
    { id: 'festival', title: '广西文旅资讯：本周民间节庆与非遗体验清单', source: '广西文化和旅游厅', time: '昨天', image: '非遗', accent: 'cinnabar' },
    { id: 'food', title: '嗦粉之外：桂林菜市场里的本地早餐地图', source: '城市画报', time: '昨天', image: '美食', accent: 'gold' }
  ],
  en: [
    { id: 'guilin-rain', title: 'Li River mist brings the best season for Guilin scenery', source: 'Guilin Daily', time: '2 hours ago', image: 'LI RIVER', accent: 'jade' },
    { id: 'yangshuo-route', title: 'Yangshuo adds three rest stops along the Yulong River cycle route', source: 'Yangshuo Release', time: '4 hours ago', image: 'CYCLING', accent: 'gold' },
    { id: 'train-ticket', title: 'Extra weekend trains from Guilin North: what to know before booking', source: 'Nanning Railway', time: '6 hours ago', image: 'RAIL', accent: 'blue' },
    { id: 'festival', title: 'This week in Guangxi: folk festivals and heritage experiences', source: 'Guangxi Culture & Tourism', time: 'Yesterday', image: 'HERITAGE', accent: 'cinnabar' },
    { id: 'food', title: 'Beyond rice noodles: a local breakfast map of Guilin markets', source: 'City Pictorial', time: 'Yesterday', image: 'FOOD', accent: 'gold' }
  ],
  'vi-VN': [
    { id: 'guilin-rain', title: 'Sông Lệch Quế Lâm: mùa sương ẩm mang vẻ đẹp núi nước đặc sắc', source: 'Nhật báo Quế Lâm', time: '2 giờ trước', image: 'SÔNG LỆCH', accent: 'jade' },
    { id: 'yangshuo-route', title: 'Dương Sóc bổ sung ba điểm nghỉ trên tuyến xe đạp bờ sông Ngộ Long', source: 'Phát hành Dương Sóc', time: '4 giờ trước', image: 'XE ĐẠP', accent: 'gold' },
    { id: 'train-ticket', title: 'Ga Quế Lâm Bắc tăng chuyến cuối tuần, lưu ý khi mua vé', source: 'Đường sắt Nam Ninh', time: '6 giờ trước', image: 'TÀU HỎA', accent: 'blue' },
    { id: 'festival', title: 'Tin du lịch Quảng Tây: lễ hội dân gian và trải nghiệm di sản tuần này', source: 'Văn hóa & Du lịch Quảng Tây', time: 'Hôm qua', image: 'DI SẢN', accent: 'cinnabar' },
    { id: 'food', title: 'Ngoài phở: bản đồ bữa sáng địa phương tại chợ Quế Lâm', source: 'Thành phố tranh ảnh', time: 'Hôm qua', image: 'ẨM THỰC', accent: 'gold' }
  ],
  'th-TH': [
    { id: 'guilin-rain', title: 'แม่น้ำหลี่ กุ้ยหลิน: ฤดูหมอกฝนคือช่วงชมทัศนียภาพที่ดีที่สุด', source: 'หนังสือพิมพ์กุ้ยหลินรายวัน', time: '2 ชั่วโมงที่แล้ว', image: 'แม่น้ำหลี่', accent: 'jade' },
    { id: 'yangshuo-route', title: 'หยางซั่วปรับเส้นทางปั่นจักรยาน เพิ่มจุดพักสามแห่งริมแม่น้ำยู่หลง', source: 'หยางซั่วรีลีส', time: '4 ชั่วโมงที่แล้ว', image: 'จักรยาน', accent: 'gold' },
    { id: 'train-ticket', title: 'สถานีกุ้ยหลินเหนือเพิ่มขบวนสุดสัปดาห์ ข้อควรรู้ก่อนจองตั๋ว', source: 'การรถไฟหนานหนิง', time: '6 ชั่วโมงที่แล้ว', image: 'รถไฟ', accent: 'blue' },
    { id: 'festival', title: 'ข่าวท่องเที่ยวกว่างซี: เทศกาลพื้นบ้านและประสบการณ์มรดกวัฒนธรรมสัปดาห์นี้', source: 'สำนักวัฒนธรรมและการท่องเที่ยวกว่างซี', time: 'เมื่อวาน', image: 'มรดก', accent: 'cinnabar' },
    { id: 'food', title: 'นอกจากก๋วยเตี๋ยว: แผนที่อาหารเช้าท้องถิ่นในตลาดกุ้ยหลิน', source: 'นิตยสารเมือง', time: 'เมื่อวาน', image: 'อาหาร', accent: 'gold' }
  ]
}
const news = computed(() => items[contentLocale.value] ?? items.en)
</script>

<template>
  <div class="news">
    <header class="news__top topbar">
      <div class="topbar__title">{{ $t('news.title') }}</div>
      <span class="news__mark" aria-hidden="true">NEWS</span>
    </header>

    <main class="news__body">
      <div class="news__intro">
        <span class="news__eyebrow">GUANGXI · TODAY</span>
        <p>{{ $t('news.subtitle') }}</p>
      </div>
      <p class="news__mock">{{ $t('news.mockNote') }}</p>

      <div class="news__list" :class="{ 'anim-stagger': news.length <= 50 }">
        <article v-for="item in news" :key="item.id" class="news__item">
          <div class="news__thumb" :class="`news__thumb--${item.accent}`" aria-hidden="true">
            <span>{{ item.image }}</span>
          </div>
          <div class="news__copy">
            <h2>{{ item.title }}</h2>
            <div class="news__meta">
              <span>{{ item.source }}</span>
              <time>{{ item.time }}</time>
            </div>
          </div>
        </article>
      </div>
    </main>
  </div>
</template>

<style scoped>
.news { min-height: 100vh; background: var(--paper); padding-bottom: calc(var(--tabbar-h) + env(safe-area-inset-bottom) + 20px); overflow-x: clip; }
.news__top { justify-content: space-between; }
.news__top .topbar__title { flex: none; }
.news__mark { color: var(--jade-700); font-family: var(--font-mono); font-size: 10px; letter-spacing: 0.16em; }
.news__body { max-width: var(--app-max); margin: 0 auto; padding: 18px 14px 0; }
.news__intro { padding: 18px; border-radius: var(--r-md); background: var(--ink-900); color: var(--text-inverse); box-shadow: var(--shadow-1); }
.news__eyebrow { color: var(--jade-300); font-family: var(--font-mono); font-size: 10px; letter-spacing: 0.14em; }
.news__intro p { margin-top: 8px; font-family: var(--font-display); font-size: 18px; font-weight: 800; line-height: 1.45; }
.news__mock { margin: 10px 2px 16px; color: var(--text-3); font-size: 11.5px; }
.news__list { display: flex; flex-direction: column; gap: 10px; }
.news__item { display: flex; align-items: stretch; gap: 12px; min-width: 0; padding: 14px; border: 0; border-radius: var(--r-md); background: var(--surface); box-shadow: var(--shadow-1); }
.news__thumb { position: relative; display: grid; place-items: center; flex: none; width: 104px; min-height: 88px; overflow: hidden; border-radius: 10px; background: var(--jade-100); color: var(--jade-700); }
.news__thumb::before, .news__thumb::after { content: ''; position: absolute; border-radius: 50%; opacity: 0.2; }
.news__thumb::before { width: 74px; height: 74px; right: -24px; top: -25px; background: currentColor; }
.news__thumb::after { width: 56px; height: 56px; left: -18px; bottom: -30px; background: currentColor; }
.news__thumb span { position: relative; z-index: 1; max-width: 100%; padding: 8px; font-family: var(--font-mono); font-size: 10px; font-weight: 700; letter-spacing: 0.06em; text-align: center; }
.news__thumb--gold { background: var(--paper-2); color: var(--text-2); }
.news__thumb--blue { background: var(--blue-soft); color: var(--river-blue-deep); }
.news__thumb--cinnabar { background: var(--cinnabar-soft); color: var(--cinnabar-deep); }
.news__copy { display: flex; flex: 1; min-width: 0; flex-direction: column; justify-content: space-between; gap: 8px; padding: 2px 0; }
.news__copy h2 { color: var(--ink-900); font-size: 14px; font-weight: 750; line-height: 1.5; overflow-wrap: anywhere; }
.news__meta { display: flex; min-width: 0; flex-wrap: wrap; align-items: center; gap: 4px 8px; color: var(--text-3); font-size: 11px; line-height: 1.4; }
.news__meta span { min-width: 0; overflow-wrap: anywhere; }
.news__meta time { flex: none; }
.news__meta time::before { content: '·'; margin-right: 8px; }
@media (max-width: 359px) {
  .news__thumb { width: 88px; }
  .news__copy h2 { font-size: 13px; }
}
</style>
