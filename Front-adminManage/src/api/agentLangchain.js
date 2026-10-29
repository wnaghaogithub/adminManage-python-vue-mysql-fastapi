import request from './request'

// 会话 CRUD（走 axios，自动带 token）
// 与现有 AI 助手共用 agent_conversations 表，两套助手看到同一份会话历史
export const listConversations = () => request.get('/agent-langchain/conversations')
export const createConversation = () => request.post('/agent-langchain/conversations')
export const deleteConversation = (id) => request.delete(`/agent-langchain/conversations/${id}`)
export const saveConversation = (id, { title, messages }) =>
  request.put(`/agent-langchain/conversations/${id}`, { title, messages })

// 自动生成会话标题（后端用 LangChain 结构化输出实现）
// strategy 对应教程的三种策略：auto（AutoStrategy，默认）/ tool（ToolStrategy）/ provider（ProviderStrategy）
export const generateTitle = (messages, strategy = 'auto') =>
  request.post('/agent-langchain/title', { messages, strategy })

// AI 助手（LangChain 版）：SSE 流式对话
// 两种记忆模式（后端 checkpointer 教程章节的落地）：
//   默认（useCheckpointer=false）：全量历史模式——每次把完整 messages 传给后端；
//   useCheckpointer=true：检查点记忆模式——只传最新一条 user 消息（history 单条），
//     后端用 InMemorySaver 按 thread_id（conversation_id）自动带出历史。
//     注意：此时 conversationId 必传（thread_id = 会话 id），且要求 history 只含本轮新消息。
// useRag 为 true 时后端先检索知识库，并以 sources 事件回传引用片段
// SSE 事件契约与现有版完全一致，解析逻辑原样复制自 api/agent.js
//
// HITL（人工介入）流程（教程《Middleware API / interrupt》落地）：
// 后端 DashboardAuthMiddleware 在用户调用 get_dashboard_stats 时触发 interrupt()，
// 把暂停信息以 SSE `interrupt` 事件推给前端。前端收到后渲染授权表单，
// 用户提交后调 resumeStream(conversationId, resumeData) 继续执行。
// SSE 事件类型：chunk / reasoning / sources / error / interrupt
export function chatStream(
  messages,
  {
    signal,
    onChunk,
    onReasoning,
    onSources,
    onInterrupt, // 收到 interrupt 事件时触发，参数：{ id, value }
    useRag = false,
    useCheckpointer = false,
    conversationId = null,
  } = {}
) {
  return fetch('/api/agent-langchain/chat', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      Authorization: `Bearer ${localStorage.getItem('admin_token') || ''}`,
    },
    body: JSON.stringify({
      messages,
      use_rag: useRag,
      use_checkpointer: useCheckpointer,
      conversation_id: conversationId,
    }),
    signal,
  }).then(async (res) => {
    if (!res.ok) {
      const data = await res.json().catch(() => ({}))
      throw new Error(data.detail || `请求失败（${res.status}）`)
    }

    const reader = res.body.getReader()
    const decoder = new TextDecoder()
    let buffer = ''

    while (true) {
      const { done, value } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })

      // 每个 SSE 事件以空行结尾，格式固定为两行：event: xxx / data: {...}
      let index
      while ((index = buffer.indexOf('\n\n')) !== -1) {
        const lines = buffer.slice(0, index).split('\n')
        buffer = buffer.slice(index + 2)
        if (lines.length < 2) continue
        const event = lines[0].slice(6).trim() // 去掉 "event:"
        const payload = JSON.parse(lines[1].slice(5).trim()) // 去掉 "data:"
        if (event === 'chunk') onChunk && onChunk(payload.delta)
        else if (event === 'reasoning') onReasoning && onReasoning(payload.delta)
        else if (event === 'sources') onSources && onSources(payload.items || [])
        else if (event === 'interrupt') onInterrupt && onInterrupt(payload) // HITL 暂停
        else if (event === 'error') throw new Error(payload.message)
      }
    }
  })
}

// HITL 恢复流：前端授权表单提交后调用，继续被 interrupt 暂停的 Agent 执行
// SSE 事件契约与 chatStream 一致（chunk / reasoning / sources / error / interrupt）
export function resumeStream(
  conversationId,
  resumeData,
  { signal, onChunk, onReasoning, onSources, onInterrupt } = {}
) {
  return fetch('/api/agent-langchain/chat/resume', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      Authorization: `Bearer ${localStorage.getItem('admin_token') || ''}`,
    },
    body: JSON.stringify({ conversation_id: conversationId, resume_data: resumeData }),
    signal,
  }).then(async (res) => {
    if (!res.ok) {
      const data = await res.json().catch(() => ({}))
      throw new Error(data.detail || `恢复失败（${res.status}）`)
    }

    const reader = res.body.getReader()
    const decoder = new TextDecoder()
    let buffer = ''

    while (true) {
      const { done, value } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })

      let index
      while ((index = buffer.indexOf('\n\n')) !== -1) {
        const lines = buffer.slice(0, index).split('\n')
        buffer = buffer.slice(index + 2)
        if (lines.length < 2) continue
        const event = lines[0].slice(6).trim()
        const payload = JSON.parse(lines[1].slice(5).trim())
        if (event === 'chunk') onChunk && onChunk(payload.delta)
        else if (event === 'reasoning') onReasoning && onReasoning(payload.delta)
        else if (event === 'sources') onSources && onSources(payload.items || [])
        else if (event === 'interrupt') onInterrupt && onInterrupt(payload)
        else if (event === 'error') throw new Error(payload.message)
      }
    }
  })
}
