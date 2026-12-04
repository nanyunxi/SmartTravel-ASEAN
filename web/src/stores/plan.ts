import { defineStore } from 'pinia'
import { ref } from 'vue'
import type { DayOrigin, Itinerary, ReplanDiff } from '@/api/types'
import { api, errCode } from '@/api/client'
import { saveSnapshot } from '@/sw/snapshot'
import { useUiStore } from './ui'

type ReplanChange = { type: 'add_poi' | 'remove_poi' | 'lock' | 'unlock'; poi_id: number; day_index?: number }

export const usePlanStore = defineStore('plan', () => {
  const current = ref<Itinerary | null>(null)
  const diff = ref<ReplanDiff | null>(null)
  const loading = ref(false)
  const error = ref<string | null>(null)
  let actionSeq = 0
  let lastKey: string | null = null
  let lastChange: ReplanChange | null = null

  function load(id: number) {
    loading.value = true
    error.value = null
    try {
      current.value = api.getItinerary(id)
      diff.value = null
    } catch (e) {
      error.value = errCode(e) ?? 'INTERNAL'
      current.value = null
    } finally { loading.value = false }
  }
  function loadByToken(token: string) {
    loading.value = true
    error.value = null
    try { current.value = api.getByShareToken(token) }
    catch (e) {
      error.value = errCode(e) ?? 'INTERNAL'
      current.value = null
    }
    finally { loading.value = false }
  }
  function reload() {
    if (current.value) current.value = api.getItinerary(current.value.id)
  }
  /* 重排必带 Idempotency-Key；同 key 10 分钟内返回同一结果 */
  function replan(change: ReplanChange) {
    if (!current.value) return null
    actionSeq += 1
    const key = `idem:${current.value.id}:${change.type}:${change.poi_id}:${change.day_index ?? 0}:${actionSeq}`
    lastKey = key
    lastChange = change
    return execReplan(key, change)
  }
  function retryLastReplan() {
    if (!current.value || !lastKey || !lastChange) return null
    return execReplan(lastKey, lastChange)
  }
  function execReplan(key: string, change: ReplanChange) {
    const ui = useUiStore()
    try {
      const r = api.replan(current.value!.id, change, key)
      current.value = r.itinerary
      diff.value = r.diff
      void saveSnapshot(r.itinerary)
      const convId = r.itinerary.conversation_id
      if (convId) {
        const type = change.type === 'lock' || change.type === 'unlock' ? 'lock' : 'replan'
        api.addTimelineNode(convId, type, api.lastMessageId(convId), r.diff.note['zh-CN'])
      }
      return r
    } catch (e) {
      ui.handleApiError(e)
      return null
    }
  }
  async function claim() {
    if (!current.value) return
    const it = api.claim(current.value.id)
    current.value = it
    return it
  }
  /* 本地编辑：出发地与卡片排序只动本机行程数据，不触发求解器与版本号。
     本地编辑函数直接改 mock db 里的对象，这里换一份深拷贝交给视图，
     保证新增的 origin / unplanned 字段也能被响应式追踪到。 */
  function commit(it: Itinerary) {
    current.value = JSON.parse(JSON.stringify(it)) as Itinerary
    return current.value
  }
  function setDayOrigin(dayIndex: number, origin: DayOrigin | null) {
    if (!current.value) return null
    return commit(api.setDayOrigin(current.value.id, dayIndex, origin))
  }
  function moveStop(fromDay: number, poiId: number, toDay: number, toIndex?: number) {
    if (!current.value) return null
    return commit(api.moveStopLocal(current.value.id, fromDay, poiId, toDay, toIndex))
  }
  function removeStop(dayIndex: number, poiId: number) {
    if (!current.value) return null
    return commit(api.removeStopLocal(current.value.id, dayIndex, poiId))
  }
  function deleteStop(dayIndex: number, poiId: number) {
    if (!current.value) return null
    return commit(api.deleteStopLocal(current.value.id, dayIndex, poiId))
  }
  function clearUnplanned(poiId: number) {
    if (!current.value) return null
    return commit(api.clearUnplanned(current.value.id, poiId))
  }
  async function saveOffline() {
    if (!current.value) return
    await saveSnapshot(current.value)
    useUiStore().toastKey('itinerary.offlineSaved', 'success')
  }

  return {
    current, diff, loading, error, load, loadByToken, reload, replan, retryLastReplan, claim, saveOffline,
    setDayOrigin, moveStop, removeStop, deleteStop, clearUnplanned
  }
})