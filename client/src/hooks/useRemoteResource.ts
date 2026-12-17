import { useCallback, useEffect, useRef, useState } from 'react'
import type { SurfaceState } from '../api/types'

export function useRemoteResource<T>(loader: () => Promise<T>, dependencies: unknown[]) {
  const [data, setData] = useState<T | null>(null)
  const [state, setState] = useState<SurfaceState>('INITIAL')
  const [error, setError] = useState<Error | null>(null)
  const request = useRef(0)
  const refresh = useCallback(async () => {
    const current = ++request.current
    setState(data ? 'REFRESHING' : 'LOADING')
    try {
      const next = await loader()
      if (current !== request.current) return
      setData(next)
      setError(null)
      setState('READY')
    } catch (caught) {
      if (current !== request.current) return
      setError(caught as Error)
      setState(data ? (navigator.onLine ? 'STALE' : 'OFFLINE_READONLY') : 'ERROR')
    }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, dependencies)
  useEffect(() => { void refresh(); return () => { request.current += 1 } }, [refresh])
  return { data, state, error, refresh }
}
