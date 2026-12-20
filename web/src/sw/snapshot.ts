import type { Itinerary } from '@/api/types'

const DB_NAME = 'zhiyou-offline'
const STORE = 'snapshots'

export interface Snapshot {
  id: number
  itinerary: Itinerary
  saved_at: string
}

function openDb(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, 1)
    req.onupgradeneeded = () => {
      if (!req.result.objectStoreNames.contains(STORE)) {
        req.result.createObjectStore(STORE, { keyPath: 'id' })
      }
    }
    req.onsuccess = () => resolve(req.result)
    req.onerror = () => reject(req.error)
  })
}

export async function saveSnapshot(itin: Itinerary): Promise<void> {
  try {
    const db = await openDb()
    await new Promise<void>((resolve, reject) => {
      const tx = db.transaction(STORE, 'readwrite')
      tx.objectStore(STORE).put({ id: itin.id, itinerary: JSON.parse(JSON.stringify(itin)), saved_at: new Date().toISOString() } satisfies Snapshot)
      tx.oncomplete = () => resolve()
      tx.onerror = () => reject(tx.error)
    })
    db.close()
    // localStorage 兜底（小体积索引）
    try {
      const idx = JSON.parse(localStorage.getItem('zhiyou.v1.snapidx') ?? '[]') as number[]
      if (!idx.includes(itin.id)) { idx.push(itin.id); localStorage.setItem('zhiyou.v1.snapidx', JSON.stringify(idx)) }
    } catch { /* ignore */ }
  } catch { /* IndexedDB 不可用时静默降级 */ }
}

export async function getSnapshot(id: number): Promise<Snapshot | null> {
  try {
    const db = await openDb()
    const result = await new Promise<Snapshot | null>((resolve, reject) => {
      const tx = db.transaction(STORE, 'readonly')
      const req = tx.objectStore(STORE).get(id)
      req.onsuccess = () => resolve((req.result as Snapshot) ?? null)
      req.onerror = () => reject(req.error)
    })
    db.close()
    return result
  } catch { return null }
}

export async function listSnapshots(): Promise<Snapshot[]> {
  try {
    const db = await openDb()
    const result = await new Promise<Snapshot[]>((resolve, reject) => {
      const tx = db.transaction(STORE, 'readonly')
      const req = tx.objectStore(STORE).getAll()
      req.onsuccess = () => resolve((req.result as Snapshot[]) ?? [])
      req.onerror = () => reject(req.error)
    })
    db.close()
    return result.sort((a, b) => b.saved_at.localeCompare(a.saved_at))
  } catch { return [] }
}

/* 删除本机离线快照（删除行程时一并清理，避免列表里留下打不开的离线条目） */
export async function deleteSnapshot(id: number): Promise<void> {
  try {
    const db = await openDb()
    await new Promise<void>((resolve, reject) => {
      const tx = db.transaction(STORE, 'readwrite')
      tx.objectStore(STORE).delete(id)
      tx.oncomplete = () => resolve()
      tx.onerror = () => reject(tx.error)
    })
    db.close()
  } catch { /* IndexedDB 不可用时静默降级 */ }
  try {
    const idx = JSON.parse(localStorage.getItem('zhiyou.v1.snapidx') ?? '[]') as number[]
    localStorage.setItem('zhiyou.v1.snapidx', JSON.stringify(idx.filter(x => x !== id)))
  } catch { /* ignore */ }
}
