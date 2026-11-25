import { defineStore } from 'pinia'
import { ref } from 'vue'
import type { Itinerary, ReplanDiff } from '@/api/types'
import { api } from '@/api/client'
import { saveSnapshot } from '@/offline/snapshot'
import { useUiStore } from './ui'

export const usePlanStore = defineStore('plan', () => {
  const current = ref<Itinerary | null>(null)
  const diff = ref<ReplanDiff | null>(null)
  const loading = ref(false)

  function load(id: number) {
    loading.value = true
    try {
      current.value = api.getItinerary(id)
      diff.value = null
    } finally { loading.value = false }
  }
  function loadByToken(token: string) {
    loading.value = true
    try { current.value = api.getByShareToken(token) } finally { loading.value = false }
  }
  function reload() {
    if (current.value) current.value = api.getItinerary(current.value.id)
  }
  function replan(change: { type: 'add_poi' | 'remove_poi' | 'lock' | 'unlock'; poi_id: number; day_index?: number }) {
    if (!current.value) return
    const ui = useUiStore()
    try {
      const r = api.replan(current.value.id, change)
      current.value = r.itinerary
      diff.value = r.diff
      void saveSnapshot(r.itinerary)
      return r
    } catch (e) {
      ui.errToast(e)
      return null
    }
  }
  async function claim() {
    if (!current.value) return
    const it = api.claim(current.value.id)
    current.value = it
    return it
  }
  async function saveOffline() {
    if (!current.value) return
    await saveSnapshot(current.value)
    useUiStore().toastKey('itinerary.offlineSaved', 'success')
  }

  return { current, diff, loading, load, loadByToken, reload, replan, claim, saveOffline }
})