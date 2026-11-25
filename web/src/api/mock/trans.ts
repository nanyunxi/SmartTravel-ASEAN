/* 出处译文缓存（机器译文，未经母语者校对 —— 界面必须如此标注）。
   硬规则：数字与中文原文逐字一致，只译措辞。 */
export const QUOTE_TRANS: Record<number, { vi: { quote: string; answer: string }; en: { quote: string; answer: string } }> = {
  101: {
    vi: { quote: 'Mở cửa quanh năm, cả ngày', answer: 'Mở cửa cả ngày quanh năm, không có cổng soát vé' },
    en: { quote: 'Open all day, year-round', answer: 'Open all day year-round, no ticket gates' }
  },
  102: {
    vi: { quote: 'Chuyến tàu cao tốc đầu tiên từ huyện Dương Sóc đi Quế Lâm Bắc là 08:34, chuyến cuối là 21:15', answer: 'Chuyến đầu 08:34, chuyến cuối 21:15, khoảng 40 chuyến mỗi ngày' },
    en: { quote: 'The first high-speed train from Yangshuo County to Guilin North departs 08:34, the last 21:15', answer: 'First 08:34, last 21:15, about 40 trains daily' }
  },
  103: {
    vi: { quote: 'Giá vé xe tuyến riêng 20 tệ, thời gian khoảng 50-60 phút; khung giờ hoạt động 07:00-17:50 nhiều chuyến', answer: 'Tuyến riêng 07:00–17:50, giá 20 tệ, khoảng 50–60 phút' },
    en: { quote: 'Shuttle fare 20 yuan, about 50-60 minutes; operating 07:00-17:50 with frequent departures', answer: 'Shuttle 07:00–17:50, fare 20 yuan, about 50–60 min' }
  },
  104: {
    vi: { quote: 'Không cần. Cổ trấn miễn phí và mở cửa cả ngày, không cần vé cũng không cần đặt trước.', answer: 'Miễn phí, mở cửa cả ngày, không cần đặt trước' },
    en: { quote: 'No. The ancient town is free and open all day, no ticket or reservation needed.', answer: 'Free, open all day, no reservation needed' }
  },
  105: {
    vi: { quote: 'Đi cổ trấn Hưng Bình giá vé 15 tệ, thời gian 20-40 phút, chuyến đầu-cuối khoảng 07:00-18:30', answer: 'Xe buýt 07:00–18:30, giá 15 tệ, khoảng 20–40 phút' },
    en: { quote: 'To Xingping Ancient Town fare 15 yuan, 20-40 minutes, first-last bus about 07:00-18:30', answer: 'Bus 07:00–18:30, fare 15 yuan, about 20–40 min' }
  },
  106: {
    vi: { quote: 'Bến Kim Long Kiều, bến Ký Mã 8:00-17:30; bến Ngộ Long Kiều v.v. 8:00-18:00', answer: 'Bến Kim Long Kiều, Ký Mã 08:00–17:30' },
    en: { quote: 'Jinlong Bridge and Jima piers 8:00-17:30; Yulong Bridge pier etc. 8:00-18:00', answer: 'Jinlong Bridge & Jima piers 08:00–17:30' }
  },
  107: {
    vi: { quote: 'Bến Kim Long Kiều, bến Ký Mã 8:00-17:30; bến Ngộ Long Kiều v.v. 8:00-18:00', answer: 'Bến Ngộ Long Kiều, Cựu Huyện, Thủy Ách Để, Vạn Cảnh 08:00–18:00' },
    en: { quote: 'Jinlong Bridge and Jima piers 8:00-17:30; Yulong Bridge pier etc. 8:00-18:00', answer: 'Yulong Bridge, Jiuxian, Shuiedi, Wanjing piers 08:00–18:00' }
  },
  108: {
    vi: { quote: '7:00-17:30', answer: 'Khung giờ hoạt động 07:00–17:30 (nguồn UGC)' },
    en: { quote: '7:00-17:30', answer: 'Operating hours 07:00–17:30 (UGC source)' }
  },
  109: {
    vi: { quote: 'Quanh năm mở cửa 08:00-17:30', answer: 'Quanh năm 08:00–17:30 (nguồn 1)' },
    en: { quote: 'Open 08:00-17:30 year-round', answer: 'Year-round 08:00–17:30 (source 1)' }
  },
  110: {
    vi: { quote: 'Thời gian mở cửa: 08:30-16:30', answer: '08:30–16:30 (nguồn 2)' },
    en: { quote: 'Opening hours: 08:30-16:30', answer: '08:30–16:30 (source 2)' }
  },
  111: {
    vi: { quote: 'Thời gian bán vé: 08:30-17:00; thời gian hoạt động: 08:30 đến khi đưa du khách cuối cùng trở về', answer: 'Bán vé 08:30–17:00; hoạt động đến khi đưa khách cuối về' },
    en: { quote: 'Ticket sales 08:30-17:00; operating 08:30 until the last visitor is brought back', answer: 'Tickets 08:30–17:00; open until last visitor returns' }
  },
  112: {
    vi: { quote: 'Thời gian mở cửa 06:00-18:00', answer: '06:00–18:00 (điều chỉnh theo mùa)' },
    en: { quote: 'Opening hours 06:00-18:00', answer: '06:00–18:00 (seasonal adjustment)' }
  },
  201: {
    vi: { quote: 'Giá vé khu thắng cảnh: vé người lớn 260 tệ/người, vé ưu đãi 130 tệ/người', answer: 'Vé người lớn 260 tệ/người (gồm vé cổng + cáp treo + sàn kính)' },
    en: { quote: 'Scenic area tickets: adult 260 yuan/person, concession 130 yuan/person', answer: 'Adult 260 yuan/person (entry + cableway + glass walkway)' }
  },
  203: {
    vi: { quote: 'Vé người lớn ¥208; tên vé "Vé cổng (gồm cáp treo khứ hồi + sàn kính)"', answer: 'Vé OTA người lớn 208 tệ (gồm cáp treo khứ hồi + sàn kính)' },
    en: { quote: 'Adult ticket ¥208; ticket name "Entry (incl. round-trip cableway + glass walkway)"', answer: 'OTA adult 208 yuan (incl. round-trip cableway + glass walkway)' }
  },
  204: {
    vi: { quote: 'Vé người lớn từ 50 tệ', answer: 'Vé người lớn từ 50 tệ (trạng thái hoạt động sau khi bị hạ hạng cần xác nhận)' },
    en: { quote: 'Adult ticket from 50 yuan', answer: 'Adult from 50 yuan (operating status after delisting unconfirmed)' }
  },
  206: {
    vi: { quote: 'Mở cửa quanh năm cả ngày; giá vé hiển thị là 0', answer: 'Khu phố miễn phí' },
    en: { quote: 'Open all day year-round; ticket price shown as 0', answer: 'Street area is free' }
  },
  207: {
    vi: { quote: 'Cổ trấn miễn phí và mở cửa cả ngày, không cần vé cũng không cần đặt trước.', answer: 'Cổ trấn miễn phí' },
    en: { quote: 'The ancient town is free and open all day, no ticket or reservation needed.', answer: 'Ancient town is free' }
  },
  208: {
    vi: { quote: 'Tuyến bè Kim Long Kiều bắt đầu từ bến Kim Long Kiều, kết thúc ở bến tổng hợp Cựu Huyện. Cách trung tâm Dương Sóc khoảng 12 km; bảng giá: Kim Long Kiều 320 tệ/bè', answer: 'Bến Kim Long Kiều 320 tệ/bè (bè đôi, khoảng 90 phút)' },
    en: { quote: 'Jinlong Bridge route starts at Jinlong Bridge pier, ends at Jiuxian pier. About 12 km from Yangshuo town; price list: Jinlong Bridge 320 yuan/raft', answer: 'Jinlong Bridge pier 320 yuan/raft (2-seat raft, ~90 min)' }
  },
  209: {
    vi: { quote: 'Trẻ em dưới 1 mét, người già trên 70 tuổi, phụ nữ mang thai không được ngồi bè vượt đập', answer: 'Trẻ dưới 1 m, người trên 70 tuổi, phụ nữ mang thai không được ngồi bè vượt đập' },
    en: { quote: 'Children under 1 meter, seniors over 70, and pregnant women cannot ride the dam-run rafts', answer: 'Under-1m children, over-70 seniors, pregnant women barred from dam-run rafts' }
  },
  210: {
    vi: { quote: 'Từ ga cao tốc Dương Sóc đi taxi khoảng 20 phút đến cổ trấn Hưng Bình', answer: 'Từ ga cao tốc Dương Sóc đi taxi khoảng 20 phút tới cổ trấn Hưng Bình' },
    en: { quote: 'About 20 minutes by taxi from Yangshuo HSR station to Xingping Ancient Town', answer: '~20 min by taxi from Yangshuo HSR station to Xingping' }
  },
  212: {
    vi: { quote: 'Giá vé cổng Tương Công Sơn 60 tệ', answer: 'Giá vé cổng 60 tệ' },
    en: { quote: 'Xianggong Hill gate price 60 yuan', answer: 'Gate price 60 yuan' }
  },
  214: {
    vi: { quote: 'Trải nghiệm sàn kính… đều phải đi bọc giày (bọc giày miễn phí)', answer: 'Sàn kính cần bọc giày (miễn phí)' },
    en: { quote: 'Glass walkway… shoe covers required (free of charge)', answer: 'Glass walkway requires shoe covers (free)' }
  },
  215: {
    vi: { quote: 'Mùa cao điểm đừng bắt taxi ở Phố Tây Dương Sóc, thuê xe điện hoặc đi bộ tiện hơn; từ chối vé giá rẻ của người chèo kéo trên đường', answer: 'Mùa cao điểm tránh taxi ở Phố Tây; từ chối vé rẻ chèo kéo' },
    en: { quote: 'In peak season do not take taxis on West Street; e-bike or walking is easier; refuse cheap tickets from street touts', answer: 'Avoid West Street taxis in peak season; refuse tout tickets' }
  }
}