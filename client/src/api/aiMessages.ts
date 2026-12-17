const reasons:Record<string,string> = {
  PRICE_NOT_CONFIGURED:'尚未填写接口价格。请编辑此连接，填写服务商公布的输入和输出价格后再测试。',
  PRICE_NOT_EFFECTIVE:'价格生效时间晚于现在。请核对价格版本和生效时间后再测试。',
  BUDGET_CURRENCY_MISMATCH:'测试预算币种与接口价格币种不同，请将两者设为相同币种。',
  REQUEST_BUDGET_EXCEEDED:'本次费用上限不足以覆盖最大可能用量。请核对价格和回答长度，再决定是否提高费用上限。',
  CONTEXT_LIMIT_EXCEEDED:'测试内容超出此连接的内容长度上限。请在连接的高级设置中核对长度限制。',
  MODEL_TASK_UNSUPPORTED:'此模型未配置回答任务，请核对模型能力设置。',
  PROVIDER_TIMEOUT:'等待模型回答超时。较大本地模型首次加载可能较慢；请在连接的高级设置中调整等待时间，最长60秒。',
  PROVIDER_AUTH_REJECTED:'接口拒绝了身份验证。请核对密钥是否有效，以及该密钥是否有使用此模型的权限。',
  PROVIDER_RATE_LIMIT:'接口暂时限制了请求频率或额度。请在服务商处核对额度，稍后再主动测试。',
  PROVIDER_HTTP_FAILURE:'接口返回了错误状态。请核对模型名称及服务商的服务状态。',
  PROVIDER_UNREACHABLE:'暂时无法连接模型服务。请检查服务是否运行，以及 NAS 到该服务的连接。',
  INVALID_MODEL_RESPONSE:'模型已返回内容，但未满足所需的完整 JSON 回答格式。请核对模型兼容性和回答长度。',
  OUTPUT_LIMIT_REACHED:'模型回答达到长度上限，尚未完整结束。请在高级设置中调整回答长度，再主动测试。',
  MODEL_IDENTITY_MISMATCH:'接口返回的模型身份与所选模型不一致，请核对模型名称和接口配置。',
  TRANSPORT_OR_PROTOCOL_FAILURE:'未完成有效回答。可能是连接中断或返回格式不兼容，请检查连接设置和模型兼容性。',
  CHECK_PERMISSION_PRICE_AND_BUDGET:'调用前检查未通过。请核对外部调用许可、价格生效时间、预算和币种。',
  USAGE_BUDGET_CONTRADICTION:'服务商返回的用量超出配置边界，需要人工核对；费用暂时未知。',
  NOT_CONFIGURED:'此模型连接尚未配置完整，请核对启用状态及密钥。',
}
export function aiReason(reason?:string) {
  return reason ? reasons[reason] ?? '本次未完成验证，请核对连接设置与模型支持范围。' : '模型暂不可用。'
}
export function aiPreflightRejected(reason?:string) {
  return ['PRICE_NOT_CONFIGURED','PRICE_NOT_EFFECTIVE','BUDGET_CURRENCY_MISMATCH','REQUEST_BUDGET_EXCEEDED','CONTEXT_LIMIT_EXCEEDED','MODEL_TASK_UNSUPPORTED','CHECK_PERMISSION_PRICE_AND_BUDGET'].includes(reason??'')
}
