import { getScenicId, scenicByCity } from './scenic'
import { getScenicImage } from './scenicImages'

export type ScenicReviewPhoto = {
  id: string
  /** dataURL（用户拍摄/相册）或打包内的静态图地址（演示数据） */
  src: string
  alt?: string
}

export type ScenicReview = {
  id: string
  scenicId: string
  scenicName: string
  rating: number
  text: string
  photos: ScenicReviewPhoto[]
  author: string
  /** 发布者浏览器标识，用于标记「我的评价」 */
  deviceId: string
  createdAt: string
}

export const MAX_REVIEW_PHOTOS = 3
export const MAX_REVIEW_TEXT = 400
export const MIN_RATING = 1
export const MAX_RATING = 5

type SeedSpec = {
  cityKey: string
  scenicName: string
  rating: number
  text: string
  author: string
  createdAt: string
  withPhoto?: boolean
}

/* 演示评价：按景区名解析真实 scenicId，图片复用该景区已打包的缩略图 */
const SEEDS: SeedSpec[] = [
  {
    cityKey: 'guilin',
    scenicName: '桂林漓江景区',
    rating: 5,
    text: 'Đi thuyền từ Trúc Giang đến Dương Sóc, hai bên bờ toàn núi đá vôi, đẹp như tranh. Nên chọn chuyến khoảng 4 giờ chiều để có nắng xiên và ít sương.',
    author: 'Trần Minh Anh',
    createdAt: '2026-11-18T16:20:00+08:00',
    withPhoto: true
  },
  {
    cityKey: 'guilin',
    scenicName: '桂林漓江景区',
    rating: 4,
    text: 'นั่งเรือจากกุ้ยหลินลงหยางซัว วิวภูเขาหินปูนสวยมาก แนะนำรอบบ่ายแก่ ๆ แดดไม่แรงและคนไม่เยอะ ถ่ายรูปออกมาดีทุกมุม',
    author: 'พิมพ์ชนก',
    createdAt: '2026-11-06T10:05:00+08:00'
  },
  {
    cityKey: 'beihai',
    scenicName: '北海银滩景区',
    rating: 5,
    text: '沙细坡缓，退潮后能往海里走出很远。傍晚人最多，建议五点前到，日落那半小时拍照最好看，记得带防晒。',
    author: '小林',
    createdAt: '2026-10-27T18:40:00+08:00',
    withPhoto: true
  },
  {
    cityKey: 'nanning',
    scenicName: '广西壮族自治区南宁市青秀区南宁青秀山风景旅游区',
    rating: 4,
    text: 'Easy metro access, shaded trails and a quiet pagoda on the ridge. A comfortable half-day walk when you want a break from the city traffic.',
    author: 'Daniel',
    createdAt: '2026-11-29T09:15:00+08:00'
  }
]

export function seedReviews(): ScenicReview[] {
  const items: ScenicReview[] = []
  SEEDS.forEach((seed, index) => {
    const record = (scenicByCity[seed.cityKey] ?? []).find(item => item.name === seed.scenicName)
    if (!record) return
    const scenicId = getScenicId(record)
    const image = seed.withPhoto ? getScenicImage(record.city, record.name) : undefined
    items.push({
      id: `seed-${scenicId}-${index}`,
      scenicId,
      scenicName: record.name,
      rating: seed.rating,
      text: seed.text,
      photos: image ? [{ id: `seed-photo-${scenicId}-${index}`, src: image.thumb.jpg, alt: record.name }] : [],
      author: seed.author,
      deviceId: 'seed',
      createdAt: seed.createdAt
    })
  })
  return items
}
