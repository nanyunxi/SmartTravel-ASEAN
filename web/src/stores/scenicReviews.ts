import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import { deviceId, getSession } from '@/api/client'
import {
  MAX_RATING,
  MAX_REVIEW_PHOTOS,
  MAX_REVIEW_TEXT,
  MIN_RATING,
  seedReviews,
  type ScenicReview,
  type ScenicReviewPhoto
} from '@/data/scenicReviews'

const STORAGE_KEY = 'zhiyou.v1.scenic-reviews'
const SEED_KEY = 'zhiyou.v1.scenic-reviews.seeded'

export type ReviewDraftInput = {
  scenicId: string
  scenicName: string
  rating: number
  text: string
  photos: ScenicReviewPhoto[]
}

export const REVIEW_STORAGE_FULL = 'REVIEW_STORAGE_FULL'

function readStored(): ScenicReview[] {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (!raw) return []
    const parsed = JSON.parse(raw) as ScenicReview[]
    return Array.isArray(parsed) ? parsed : []
  } catch {
    return []
  }
}

function writeStored(items: ScenicReview[]) {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(items))
    return true
  } catch {
    return false
  }
}

function byNewest(a: ScenicReview, b: ScenicReview) {
  return b.createdAt.localeCompare(a.createdAt)
}

function initialItems() {
  const stored = readStored()
  let seeded = false
  try { seeded = localStorage.getItem(SEED_KEY) === '1' } catch { /* 存储不可用时仅展示内存数据 */ }
  if (seeded) return stored.sort(byNewest)
  const merged = [...seedReviews(), ...stored]
  if (writeStored(merged)) {
    try { localStorage.setItem(SEED_KEY, '1') } catch { /* 下次进入再试 */ }
  }
  return merged.sort(byNewest)
}

export const useScenicReviewStore = defineStore('scenicReviews', () => {
  const items = ref<ScenicReview[]>(initialItems())
  const me = deviceId()
  const author = computed(() => getSession()?.user.display_name ?? '')

  function forScenic(scenicId: string) {
    return items.value.filter(item => item.scenicId === scenicId).sort(byNewest)
  }

  function summary(scenicId: string) {
    const list = forScenic(scenicId)
    if (!list.length) return { count: 0, average: 0 }
    const total = list.reduce((sum, item) => sum + item.rating, 0)
    return { count: list.length, average: total / list.length }
  }

  function isMine(review: ScenicReview) {
    return review.deviceId === me
  }

  function commit(next: ScenicReview[]) {
    const previous = items.value
    items.value = next.sort(byNewest)
    if (!writeStored(items.value)) {
      items.value = previous
      throw new Error(REVIEW_STORAGE_FULL)
    }
  }

  function add(input: ReviewDraftInput) {
    const rating = Math.min(MAX_RATING, Math.max(MIN_RATING, Math.round(input.rating)))
    const review: ScenicReview = {
      id: `rv-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`,
      scenicId: input.scenicId,
      scenicName: input.scenicName,
      rating,
      text: input.text.trim().slice(0, MAX_REVIEW_TEXT),
      photos: input.photos.slice(0, MAX_REVIEW_PHOTOS),
      author: author.value,
      deviceId: me,
      createdAt: new Date().toISOString()
    }
    commit([review, ...items.value])
    return review
  }

  function remove(id: string) {
    const target = items.value.find(item => item.id === id)
    if (!target || !isMine(target)) return false
    commit(items.value.filter(item => item.id !== id))
    return true
  }

  return { items, me, forScenic, summary, isMine, add, remove }
})
