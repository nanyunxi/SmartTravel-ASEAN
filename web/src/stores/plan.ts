import { defineStore } from 'pinia'
import { ref } from 'vue'
import type { DayOrigin, Itinerary, MaybePromise, ReplanChange, ReplanDiff } from '@/api/types'
import { USE_HTTP, api, errCode } from '@/api/client'
import { saveSnapshot } from '@/sw/snapshot'
import { useUiStore } from './ui'

export const usePlanStore = defineStore('plan', () => {
  const current = ref<Itinerary | null>(null)
  const diff = ref<ReplanDiff | null>(null)
  const loading = ref(false)
  const error = ref<string | null>(null)
  /* 最近一次重排失败的错误码（成功后清空）：调用方（途径点添加）据此决定
     是否走「放宽单日上限」重试——NO_FIT=当天满，放宽才有意义。 */
  const lastErrorCode = ref<string | null>(null)
  let actionSeq = 0
  let lastKey: string | null = null
  let lastChange: ReplanChange | null = null

  /* mock 同步返回：就地处理，不经过加载态（与原先行为一致）；
     真实后端返回 Promise：等待期间显示骨架屏 */
  function run<T>(pending: () => MaybePromise<T>, onDone: (value: T) => void, onFail: (e: unknown) => void): Promise<void> {
    let value: MaybePromise<T>
    try {
      value = pending()
    } catch (e) {
      onFail(e)
      return Promise.resolve()
    }
    if (!(value instanceof Promise)) {
      try { onDone(value) } catch (e) { onFail(e) }
      return Promise.resolve()
    }
    loading.value = true
    return value.then(onDone, onFail).finally(() => { loading.value = false })
  }
  function fail(e: unknown) {
    error.value = errCode(e) ?? 'INTERNAL'
    current.value = null
  }

  function load(id: number) {
    error.value = null
    return run(() => api.getItinerary(id), it => { current.value = it; diff.value = null }, fail)
  }
  function loadByToken(token: string) {
    error.value = null
    return run(() => api.getByShareToken(token), it => { current.value = it }, fail)
  }
  function reload() {
    if (!current.value) return
    const pending = api.getItinerary(current.value.id)
    if (pending instanceof Promise) void pending.then(it => { current.value = it }).catch(e => useUiStore().handleApiError(e))
    else current.value = pending
  }
  /* 重排必带 Idempotency-Key；同 key 10 分钟内返回同一结果。
     mock 同步完成；真实后端要等服务端重排，调用方须 await。
     change 类型用 api/types 的 ReplanChange（add_poi 支持可选 slot 时段偏好）。 */
  function replan(change: ReplanChange) {
    if (!current.value) return Promise.resolve(null)
    actionSeq += 1
    const key = `idem:${current.value.id}:${change.type}:${change.poi_id}:${change.day_index ?? 0}:${actionSeq}`
    lastKey = key
    lastChange = change
    return execReplan(key, change)
  }
  function retryLastReplan() {
    if (!current.value || !lastKey || !lastChange) return Promise.resolve(null)
    return execReplan(lastKey, lastChange)
  }
  async function execReplan(key: string, change: ReplanChange) {
    const ui = useUiStore()
    try {
      const r = await api.replan(current.value!.id, change, key)
      current.value = r.itinerary
      diff.value = r.diff
      lastErrorCode.value = null
      void saveSnapshot(r.itinerary)
      const convId = r.itinerary.conversation_id
      if (convId) {
        const type = change.type === 'lock' || change.type === 'unlock' ? 'lock' : 'replan'
        api.addTimelineNode(convId, type, api.lastMessageId(convId), r.diff.note['zh-CN'])
      }
      return r
    } catch (e) {
      ui.handleApiError(e)
      lastErrorCode.value = errCode(e) ?? 'INTERNAL'
      return null
    }
  }
  async function claim() {
    if (!current.value) return
    const it = await api.claim(current.value.id)
    current.value = it
    return it
  }
  /* 本地编辑：出发地与卡片排序只动本机行程数据，不触发求解器与版本号。
     本地编辑函数直接改存储里的对象，这里换一份深拷贝交给视图，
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
    const ui = useUiStore()
    try {
      // 真实后端：登录用户的行程先让服务端重建快照；匿名行程该接口仅所有者可用，只存本机
      if (USE_HTTP && current.value.user_id) await api.buildOfflineSnapshot(current.value.id)
      await saveSnapshot(current.value)
      ui.toastKey('itinerary.offlineSaved', 'success')
    } catch (e) {
      ui.handleApiError(e)
    }
  }

  return {
    current, diff, loading, error, lastErrorCode, load, loadByToken, reload, replan, retryLastReplan, claim, saveOffline,
    setDayOrigin, moveStop, removeStop, deleteStop, clearUnplanned
  }
})
