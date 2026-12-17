export type ConnectivityMode = 'ONLINE' | 'OFFLINE_READ_ONLY'

export function connectivityMode(online: boolean): ConnectivityMode {
  return online ? 'ONLINE' : 'OFFLINE_READ_ONLY'
}

export function mutationAllowed(online: boolean): boolean {
  return connectivityMode(online) === 'ONLINE'
}

// S06 deliberately has no browser-side financial mutation queue. A lost
// connection preserves the last rendered read model and fails every write.
export const OFFLINE_MUTATION_QUEUE_SUPPORTED = false
