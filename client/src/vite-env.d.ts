/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_API_BASE?: string
  readonly VITE_ECONOMIC_AS_OF?: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}
