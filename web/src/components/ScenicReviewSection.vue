<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { Popup as VanPopup } from 'vant'
import { MAX_RATING, MAX_REVIEW_PHOTOS, MAX_REVIEW_TEXT, MIN_RATING, type ScenicReview, type ScenicReviewPhoto } from '@/data/scenicReviews'
import { REVIEW_STORAGE_FULL, useScenicReviewStore } from '@/stores/scenicReviews'
import { useUiStore } from '@/stores/ui'

const props = defineProps<{ scenicId: string; scenicName: string }>()

const { t, locale } = useI18n()
const ui = useUiStore()
const store = useScenicReviewStore()

const rating = ref(0)
const text = ref('')
const photos = ref<ScenicReviewPhoto[]>([])
const sending = ref(false)
const cameraInput = ref<HTMLInputElement | null>(null)
const albumInput = ref<HTMLInputElement | null>(null)
const activePhoto = ref<ScenicReviewPhoto | null>(null)
const showViewer = ref(false)

const list = computed(() => store.forScenic(props.scenicId))
const summary = computed(() => store.summary(props.scenicId))
const canSubmit = computed(() => rating.value >= MIN_RATING && (!!text.value.trim() || photos.value.length > 0))

const MAX_SIDE = 1280
const JPEG_QUALITY = 0.72

function loadImage(url: string) {
  return new Promise<HTMLImageElement>((resolve, reject) => {
    const image = new Image()
    image.onload = () => resolve(image)
    image.onerror = () => reject(new Error('IMAGE_DECODE_FAILED'))
    image.src = url
  })
}

/* 手机原图动辄 4–8MB，压到长边 1280 的 JPEG 再存，避免占满 localStorage */
async function toPhoto(file: File): Promise<ScenicReviewPhoto> {
  const url = URL.createObjectURL(file)
  try {
    const image = await loadImage(url)
    const scale = Math.min(1, MAX_SIDE / Math.max(image.naturalWidth, image.naturalHeight))
    const width = Math.max(1, Math.round(image.naturalWidth * scale))
    const height = Math.max(1, Math.round(image.naturalHeight * scale))
    const canvas = document.createElement('canvas')
    canvas.width = width
    canvas.height = height
    const context = canvas.getContext('2d')
    if (!context) throw new Error('CANVAS_UNAVAILABLE')
    context.drawImage(image, 0, 0, width, height)
    return {
      id: `ph-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`,
      src: canvas.toDataURL('image/jpeg', JPEG_QUALITY),
      alt: props.scenicName
    }
  } finally {
    URL.revokeObjectURL(url)
  }
}

async function onPick(event: Event) {
  const input = event.target as HTMLInputElement
  const picked = Array.from(input.files ?? [])
  input.value = ''
  if (!picked.length) return
  const room = MAX_REVIEW_PHOTOS - photos.value.length
  if (room <= 0) {
    ui.toast(t('scenicReviews.photoLimit', { n: MAX_REVIEW_PHOTOS }))
    return
  }
  if (picked.length > room) ui.toast(t('scenicReviews.photoLimit', { n: MAX_REVIEW_PHOTOS }))
  sending.value = true
  try {
    for (const file of picked.slice(0, room)) {
      if (!file.type.startsWith('image/')) continue
      photos.value.push(await toPhoto(file))
    }
  } catch {
    ui.toast(t('scenicReviews.photoFailed'), 'fail')
  } finally {
    sending.value = false
  }
}

function removePhoto(index: number) {
  photos.value.splice(index, 1)
}

function submit() {
  if (rating.value < MIN_RATING) {
    ui.toast(t('scenicReviews.ratingRequired'))
    return
  }
  if (!text.value.trim() && !photos.value.length) {
    ui.toast(t('scenicReviews.contentRequired'))
    return
  }
  try {
    store.add({ scenicId: props.scenicId, scenicName: props.scenicName, rating: rating.value, text: text.value, photos: photos.value })
    rating.value = 0
    text.value = ''
    photos.value = []
    ui.toast(t('scenicReviews.submitted'), 'success')
  } catch (error) {
    const full = error instanceof Error && error.message === REVIEW_STORAGE_FULL
    ui.toast(full ? t('scenicReviews.quota') : t('scenicReviews.photoFailed'), 'fail')
  }
}

async function askDelete(item: ScenicReview) {
  const ok = await ui.confirm(t('scenicReviews.deleteTitle'), t('scenicReviews.deleteBody'))
  if (!ok) return
  if (store.remove(item.id)) ui.toast(t('scenicReviews.deleted'), 'success')
}

function openPhoto(photo: ScenicReviewPhoto) {
  activePhoto.value = photo
  showViewer.value = true
}

function initial(item: ScenicReview) {
  return (item.author.trim() || t('scenicReviews.anonymous')).slice(0, 1).toUpperCase()
}

function dateText(value: string) {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  return date.toLocaleDateString(locale.value, { year: 'numeric', month: 'short', day: 'numeric' })
}
</script>

<template>
  <section class="reviews" aria-labelledby="scenic-review-title">
    <header class="reviews__head">
      <div>
        <h3 id="scenic-review-title">{{ t('scenicReviews.title') }}</h3>
        <p v-if="summary.count" class="reviews__meta">
          <strong>{{ summary.average.toFixed(1) }}</strong>
          <span>{{ t('scenicReviews.count', { n: summary.count }) }}</span>
        </p>
        <p v-else class="reviews__meta">{{ t('scenicReviews.empty') }}</p>
      </div>
      <div v-if="summary.count" class="reviews__stars reviews__stars--static" :aria-label="t('scenicReviews.ratingText', { n: Math.round(summary.average) })">
        <svg v-for="i in MAX_RATING" :key="i" class="reviews__star" :class="{ 'reviews__star--on': i <= Math.round(summary.average) }" viewBox="0 0 24 24" aria-hidden="true">
          <path d="M12 2.7l2.9 5.88 6.49.95-4.7 4.58 1.11 6.47L12 17.52l-5.8 3.06 1.11-6.47-4.7-4.58 6.49-.95L12 2.7Z" />
        </svg>
      </div>
    </header>

    <form class="reviews__form" @submit.prevent="submit">
      <p id="scenic-review-rating" class="reviews__label">{{ t('scenicReviews.rating') }}</p>
      <div class="reviews__stars" role="radiogroup" aria-labelledby="scenic-review-rating">
        <button
          v-for="i in MAX_RATING"
          :key="i"
          type="button"
          role="radio"
          class="reviews__starbtn"
          :aria-checked="rating === i"
          :aria-label="t('scenicReviews.ratingText', { n: i })"
          @click="rating = i"
        >
          <svg class="reviews__star" :class="{ 'reviews__star--on': i <= rating }" viewBox="0 0 24 24" aria-hidden="true">
            <path d="M12 2.7l2.9 5.88 6.49.95-4.7 4.58 1.11 6.47L12 17.52l-5.8 3.06 1.11-6.47-4.7-4.58 6.49-.95L12 2.7Z" />
          </svg>
        </button>
      </div>

      <textarea
        v-model="text"
        class="field reviews__input"
        rows="3"
        :maxlength="MAX_REVIEW_TEXT"
        :placeholder="t('scenicReviews.placeholder')"
        :aria-label="t('scenicReviews.placeholder')"
      />

      <div class="reviews__photos">
        <figure v-for="(photo, index) in photos" :key="photo.id" class="reviews__thumb">
          <img :src="photo.src" :alt="photo.alt || scenicName">
          <button type="button" class="reviews__thumbdel" :aria-label="t('scenicReviews.removePhoto')" @click="removePhoto(index)">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6.4 5 5.6 5.6L17.6 5 19 6.4 13.4 12 19 17.6 17.6 19 12 13.4 6.4 19 5 17.6 10.6 12 5 6.4 6.4 5Z" /></svg>
          </button>
        </figure>
        <template v-if="photos.length < MAX_REVIEW_PHOTOS">
          <button type="button" class="reviews__add" :disabled="sending" @click="cameraInput?.click()">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 3h6l1.4 2H20a1 1 0 0 1 1 1v13a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1h3.6L9 3Zm3 5a5 5 0 1 0 0 10 5 5 0 0 0 0-10Zm0 2a3 3 0 1 1 0 6 3 3 0 0 1 0-6Z" /></svg>
            <span>{{ t('scenicReviews.camera') }}</span>
          </button>
          <button type="button" class="reviews__add" :disabled="sending" @click="albumInput?.click()">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 4h16a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1Zm1 2v10.6l4.3-4.3 3 3 3.7-3.7 3 3V6H5Zm4 2a1.8 1.8 0 1 1 0 3.6A1.8 1.8 0 0 1 9 8Z" /></svg>
            <span>{{ t('scenicReviews.album') }}</span>
          </button>
        </template>
        <input ref="cameraInput" type="file" accept="image/*" capture="environment" hidden @change="onPick">
        <input ref="albumInput" type="file" accept="image/*" hidden @change="onPick">
      </div>

      <p class="reviews__hint">{{ t('scenicReviews.photoHint', { n: MAX_REVIEW_PHOTOS }) }}</p>
      <button type="submit" class="btn btn--primary btn--block" :disabled="sending">
        {{ sending ? t('common.loading') : t('scenicReviews.submit') }}
      </button>
    </form>

    <ul v-if="list.length" class="reviews__list">
      <li v-for="item in list" :key="item.id" class="review">
        <div class="review__top">
          <span class="review__avatar" aria-hidden="true">{{ initial(item) }}</span>
          <div class="review__who">
            <strong>{{ item.author.trim() || t('scenicReviews.anonymous') }}</strong>
            <small>{{ dateText(item.createdAt) }}<template v-if="store.isMine(item)"> · {{ t('scenicReviews.mine') }}</template></small>
          </div>
          <button v-if="store.isMine(item)" type="button" class="review__del" @click="askDelete(item)">{{ t('scenicReviews.delete') }}</button>
        </div>
        <div class="review__stars" :aria-label="t('scenicReviews.ratingText', { n: item.rating })">
          <svg v-for="i in MAX_RATING" :key="i" class="reviews__star" :class="{ 'reviews__star--on': i <= item.rating }" viewBox="0 0 24 24" aria-hidden="true">
            <path d="M12 2.7l2.9 5.88 6.49.95-4.7 4.58 1.11 6.47L12 17.52l-5.8 3.06 1.11-6.47-4.7-4.58 6.49-.95L12 2.7Z" />
          </svg>
        </div>
        <p v-if="item.text" class="review__text">{{ item.text }}</p>
        <div v-if="item.photos.length" class="review__photos">
          <button v-for="photo in item.photos" :key="photo.id" type="button" @click="openPhoto(photo)">
            <img :src="photo.src" :alt="photo.alt || item.scenicName" loading="lazy" decoding="async">
          </button>
        </div>
      </li>
    </ul>

    <van-popup v-model:show="showViewer" position="center" :style="{ width: '100%', height: '100dvh', background: '#000000' }">
      <div v-if="activePhoto" class="reviews__viewer">
        <button type="button" class="reviews__viewerclose" :aria-label="t('common.close')" @click="showViewer = false">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6.4 5 5.6 5.6L17.6 5 19 6.4 13.4 12 19 17.6 17.6 19 12 13.4 6.4 19 5 17.6 10.6 12 5 6.4 6.4 5Z" /></svg>
        </button>
        <img :src="activePhoto.src" :alt="activePhoto.alt || scenicName">
      </div>
    </van-popup>
  </section>
</template>

<style scoped>
.reviews { margin-top: 12px; padding: 14px; border: 1px solid var(--mini-line); border-radius: var(--mini-radius-md); background: var(--mini-surface); }
.reviews__head { display: flex; align-items: flex-start; justify-content: space-between; gap: 10px; }
.reviews__head h3 { color: var(--mini-text); font-size: 15px; font-weight: 800; }
.reviews__meta { display: flex; align-items: baseline; gap: 6px; margin-top: 6px; color: var(--text-3); font-size: 12px; line-height: 1.5; }
.reviews__meta strong { color: var(--mini-primary-deep); font-size: 17px; font-weight: 800; }
.reviews__stars { display: flex; align-items: center; gap: 2px; }
.reviews__stars--static { flex: none; padding-top: 2px; }
.reviews__starbtn { display: grid; place-items: center; width: 40px; height: 44px; padding: 0; border: 0; background: transparent; cursor: pointer; }
.reviews__star { width: 26px; height: 26px; fill: var(--line); transition: fill var(--mini-dur-fast), transform var(--mini-dur-fast); }
.reviews__stars--static .reviews__star { width: 14px; height: 14px; }
.reviews__star--on { fill: var(--mini-primary); }
.reviews__starbtn:active .reviews__star { transform: scale(0.9); }
.reviews__form { margin-top: 12px; padding-top: 12px; border-top: 1px solid var(--mini-line-soft); }
.reviews__label { color: var(--text-3); font-size: 12px; font-weight: 600; }
.reviews__form .reviews__stars { margin: 2px 0 8px -8px; }
.reviews__input { resize: none; margin-bottom: 10px; font-size: 14px; line-height: 1.6; }
.reviews__photos { display: flex; flex-wrap: wrap; gap: 6px; }
.reviews__thumb { position: relative; width: 76px; height: 76px; margin: 0; overflow: hidden; border-radius: 10px; background: var(--mini-bg); }
.reviews__thumb img { display: block; width: 100%; height: 100%; object-fit: cover; }
.reviews__thumbdel { position: absolute; top: 0; right: 0; display: grid; place-items: center; width: 26px; height: 26px; padding: 0; border: 0; border-radius: 0 10px 0 10px; background: rgba(10, 23, 34, 0.62); color: #ffffff; cursor: pointer; }
.reviews__thumbdel svg { width: 13px; height: 13px; fill: currentColor; }
.reviews__add { display: flex; align-items: center; flex-direction: column; justify-content: center; gap: 4px; width: 76px; height: 76px; padding: 0; border: 1px dashed var(--line-strong); border-radius: 10px; background: var(--mini-surface); color: var(--mini-primary-deep); font-size: 10.5px; font-weight: 600; line-height: 1.2; cursor: pointer; }
.reviews__add svg { width: 20px; height: 20px; fill: currentColor; }
.reviews__add:disabled { opacity: 0.55; cursor: default; }
.reviews__hint { margin: 8px 0 12px; color: var(--text-3); font-size: 10.5px; line-height: 1.5; }
.reviews__list { display: flex; flex-direction: column; gap: 10px; margin: 14px 0 0; padding: 14px 0 0; border-top: 1px solid var(--mini-line-soft); list-style: none; }
.review { padding: 12px; border-radius: 12px; background: var(--mini-bg); }
.review__top { display: flex; align-items: center; gap: 8px; }
.review__avatar { display: grid; flex: none; place-items: center; width: 30px; height: 30px; border-radius: 50%; background: var(--mini-primary-soft); color: var(--mini-primary-deep); font-size: 13px; font-weight: 800; }
.review__who { display: flex; flex: 1; min-width: 0; flex-direction: column; gap: 2px; }
.review__who strong { overflow: hidden; color: var(--mini-text); font-size: 13px; font-weight: 700; white-space: nowrap; text-overflow: ellipsis; }
.review__who small { color: var(--text-3); font-size: 10.5px; }
.review__del { flex: none; min-height: 32px; padding: 0 8px; border: 1px solid var(--mini-line); border-radius: 8px; background: var(--mini-surface); color: var(--text-3); font-size: 11px; cursor: pointer; }
.review__stars { display: flex; gap: 2px; margin-top: 8px; }
.review__stars .reviews__star { width: 13px; height: 13px; }
.review__text { margin-top: 6px; color: var(--mini-text); font-size: 13px; line-height: 1.7; white-space: pre-line; overflow-wrap: anywhere; }
.review__photos { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 6px; margin-top: 8px; }
.review__photos button { min-width: 0; aspect-ratio: 1 / 1; padding: 0; overflow: hidden; border: 0; border-radius: 8px; background: var(--mini-surface); cursor: pointer; }
.review__photos img { display: block; width: 100%; height: 100%; object-fit: cover; }
.reviews__viewer { position: relative; display: grid; place-items: center; width: 100%; height: 100%; padding: 44px 12px 12px; }
.reviews__viewer img { display: block; max-width: 100%; max-height: 100%; object-fit: contain; }
.reviews__viewerclose { position: absolute; z-index: 2; top: calc(8px + env(safe-area-inset-top)); right: 12px; display: grid; place-items: center; width: 44px; height: 44px; border: 1px solid rgba(255, 255, 255, 0.4); border-radius: 50%; background: rgba(0, 0, 0, 0.55); color: #ffffff; cursor: pointer; }
.reviews__viewerclose svg { width: 20px; height: 20px; fill: currentColor; }
.reviews__starbtn:focus-visible, .reviews__add:focus-visible, .review__del:focus-visible, .review__photos button:focus-visible, .reviews__thumbdel:focus-visible, .reviews__viewerclose:focus-visible { outline: 2px solid var(--mini-primary); outline-offset: 2px; }
</style>
