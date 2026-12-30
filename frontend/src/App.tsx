import { usePath } from '@/lib/route'
import { Home } from '@/pages/Home'
import { Workspace } from '@/pages/Workspace'

export default function App() {
  const projectId = usePath().match(/^\/p\/([\w-]+)$/)?.[1]
  return projectId ? <Workspace key={projectId} projectId={projectId} /> : <Home />
}
