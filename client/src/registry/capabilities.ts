export const clientCapabilities = {
  familyWealthMap: { id: 'ui.wealth_map', stage: 'S05', fallback: 'UNAVAILABLE' },
  accounts: { id: 'core.accounts', stage: 'S04', fallback: 'UNAVAILABLE' },
  liabilities: { id: 'api.liabilities', stage: 'S05', fallback: 'UNAVAILABLE' },
  ledger: { id: 'core.ledger', stage: 'S04', fallback: 'UNAVAILABLE' },
  correction: { id: 'core.correction', stage: 'S04', fallback: 'REVIEW_REQUIRED' },
  phoneReceive: { id: 'ui.phone_receive', stage: 'S05', fallback: 'PWOS_RECEIVE_HOST_REQUIRED' },
  inboxReceive: { id: 'api.inbox_receive_session', stage: 'S05', fallback: 'UNAVAILABLE' },
  aiDrawer: { id: 'ui.ai_drawer_shell', stage: 'S12', fallback: 'UNAVAILABLE' },
  realAssets: { id: 'real_asset.shell', stage: 'S09', fallback: 'UNAVAILABLE' },
} as const
