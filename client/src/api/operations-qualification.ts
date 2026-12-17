import { operations, type Operation, type OperationsStatus } from './operations'

// Refresh only read authority before the approved intent is submitted. Never
// change its manifest/key, replay a POST, or turn a changed target into consent.
export async function qualifyLifecycleRequest(
  operation: Operation, manifest: string | null,
  read: () => Promise<OperationsStatus> = operations.status,
  pause: () => Promise<void> = () => new Promise(resolve => window.setTimeout(resolve, 2000)),
): Promise<OperationsStatus> {
  for (let attempt = 0; attempt < 20; attempt++) {
    const current = await read()
    if (!current.can_operate || current.operations_agent !== 'ONLINE' || current.current_job) {
      throw new Error('运维服务未就绪或已有任务；本次没有提交新操作')
    }
    const target = operation === 'rollback' ? current.rollback_manifest_sha256 : current.available_version?.manifest_sha256
    if (current.supported_commands.includes(operation) && target === manifest && manifest !== null) return current
    if (current.nas_status !== 'UNVERIFIED') {
      throw new Error('更新或回滚目标已变化，请重新查看并确认；本次没有提交新操作')
    }
    if (attempt < 19) await pause()
  }
  throw new Error('NAS 更新资格核验尚未完成；本次没有提交新操作，请稍后重试')
}
