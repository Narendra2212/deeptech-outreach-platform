import { useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  Bot,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Loader2,
  Send,
  ShieldAlert,
  Sparkles,
  Trash2,
  Wrench,
  X,
} from 'lucide-react';
import { api } from '@/lib/api';
import { cn } from '@/lib/cn';
import type { JellyExpressionId } from '../expressions/states';

export interface JellyPageContext {
  page: string;
  title?: string;
  campaignId?: number;
  campaignName?: string;
  campaignState?: string;
  summary?: Record<string, unknown>;
}

interface ToolTraceItem {
  step: number;
  tool_name: string;
  side_effect: string;
  ok: boolean;
  duration_ms: number;
  output_preview?: string;
  error?: string | null;
}

interface ProposedActionItem {
  tool_name: string;
  arguments: Record<string, unknown>;
}

interface AgentRunApiResponse {
  trace_id: string;
  status: 'completed' | 'awaiting_approval' | 'refused' | 'failed';
  character: string;
  skill_used?: string | null;
  pack_used?: string | null;
  output: string;
  refusal_reason?: string | null;
  proposed_action?: ProposedActionItem | null;
  tool_trace?: ToolTraceItem[];
  warnings?: string[];
  tokens_used?: number;
  provider?: string;
  model?: string;
  jelly?: {
    character?: string;
    expression?: JellyExpressionId;
    message?: string;
  };
}

interface ChatMessage {
  id: string;
  role: 'user' | 'assistant';
  text: string;
  persona?: string;
  status?: AgentRunApiResponse['status'];
  skillUsed?: string | null;
  model?: string;
  toolTrace?: ToolTraceItem[];
  warnings?: string[];
  proposedAction?: ProposedActionItem | null;
}

const PERSONAS = [
  { id: 'jelly', label: 'Jelly', hint: 'Workspace Copilot' },
  { id: 'scout', label: 'Scout', hint: 'Outreach & Sales' },
  { id: 'atlas', label: 'Atlas', hint: 'Fundraising & VCs' },
  { id: 'ledger', label: 'Ledger', hint: 'Finance & CFO' },
] as const;

function buildQuickPrompts(pageContext: JellyPageContext | null, pathname: string): string[] {
  if (pageContext?.page === 'campaigns' && pageContext.campaignId) {
    return [
      `Inspect campaign #${pageContext.campaignId} ("${pageContext.campaignName ?? 'current'}") and tell me what is blocking sends or needs attention.`,
      'Check our outbound mail readiness, active sender, and recent campaigns.',
      `Suggest a sharper follow-up email angle for queued recipients in campaign #${pageContext.campaignId}.`,
    ];
  }
  if (pathname.includes('/capital/fundraising')) {
    return [
      'Give me a workspace briefing and search our investor pipeline for deep-tech funds.',
      'Draft a concise investor update outline using our verified company profile.',
    ];
  }
  if (pathname.includes('/growth/sales')) {
    return [
      'Give me a workspace briefing on our sales CRM accounts and active campaigns.',
      'List recent campaigns and check our outbound email readiness.',
    ];
  }
  return [
    'Give me a live workspace briefing: mail readiness, campaigns, CRM & investor counts.',
    'List my recent email outreach campaigns and their current status.',
    'Show our verified Aerora Dynamics company profile facts.',
  ];
}

export function JellyChatDrawer({
  open,
  onClose,
  pageContext,
  initialPrompt,
  onConsumedPrompt,
  onJellySignal,
}: {
  open: boolean;
  onClose: () => void;
  pageContext: JellyPageContext | null;
  initialPrompt?: string | null;
  onConsumedPrompt?: () => void;
  onJellySignal: (expr: JellyExpressionId, msg?: string) => void;
}) {
  const [persona, setPersona] = useState<'jelly' | 'scout' | 'atlas' | 'ledger'>('jelly');
  const [input, setInput] = useState('');
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [sending, setSending] = useState(false);
  const [expandedTraceId, setExpandedTraceId] = useState<string | null>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    if (!open) return;
    const timer = window.setTimeout(() => inputRef.current?.focus(), 60);
    return () => window.clearTimeout(timer);
  }, [open]);

  useEffect(() => {
    if (open && initialPrompt) {
      setInput(initialPrompt);
      onConsumedPrompt?.();
    }
  }, [open, initialPrompt, onConsumedPrompt]);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [open, onClose]);

  useEffect(() => {
    scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight, behavior: 'smooth' });
  }, [messages, sending]);

  if (!open) return null;

  const pathname = typeof window !== 'undefined' ? window.location.pathname : '/app';
  const quickPrompts = buildQuickPrompts(pageContext, pathname);

  const sendGoal = async (rawText: string) => {
    const goal = rawText.trim();
    if (!goal || sending) return;
    const userMsg: ChatMessage = {
      id: `u-${Date.now()}`,
      role: 'user',
      text: goal,
    };
    setMessages((prev) => [...prev, userMsg]);
    setInput('');
    setSending(true);
    onJellySignal('thinking', `${persona === 'jelly' ? 'Jelly' : persona} is checking live workspace tools…`);

    try {
      const res = await api.post<AgentRunApiResponse>('/api/v2/agents/run', {
        goal,
        character: persona,
        max_steps: 6,
        extra_context: {
          current_route: pathname,
          ...(pageContext ? { active_page: pageContext } : {}),
        },
      });
      const text =
        res.status === 'refused'
          ? res.refusal_reason || 'This request was declined by workspace policy.'
          : res.output || res.jelly?.message || 'Completed.';
      setMessages((prev) => [
        ...prev,
        {
          id: res.trace_id || `a-${Date.now()}`,
          role: 'assistant',
          text,
          persona: res.character,
          status: res.status,
          skillUsed: res.skill_used,
          model: res.model,
          toolTrace: res.tool_trace ?? [],
          warnings: res.warnings ?? [],
          proposedAction: res.proposed_action ?? null,
        },
      ]);
      const expr: JellyExpressionId =
        res.jelly?.expression ??
        (res.status === 'awaiting_approval' || res.status === 'refused' ? 'alert' : 'proud');
      onJellySignal(expr, res.jelly?.message);
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Agent service request failed';
      setMessages((prev) => [
        ...prev,
        {
          id: `err-${Date.now()}`,
          role: 'assistant',
          text: msg,
          persona,
          status: 'failed',
        },
      ]);
      onJellySignal('alert', msg);
    } finally {
      setSending(false);
    }
  };

  return (
    <div className="fixed inset-0 z-[60] flex justify-end bg-black/25 backdrop-blur-[1px]">
      <div className="flex-1" onClick={onClose} aria-hidden="true" />
      <aside
        role="dialog"
        aria-label="Jelly Workspace Copilot"
        className="flex h-full w-full max-w-lg flex-col border-l border-[var(--border)] bg-[var(--surface)] text-[var(--ink)] shadow-2xl"
      >
        {/* Header */}
        <div className="flex items-center justify-between border-b border-[var(--border)] px-4 py-3">
          <div className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center rounded-xl bg-[var(--accent)]/15 text-[var(--accent)]">
              <Sparkles className="h-4 w-4" />
            </div>
            <div>
              <div className="flex items-center gap-2 text-sm font-semibold">
                <span>Jelly Workspace Copilot</span>
                <kbd className="rounded border border-[var(--border)] bg-[var(--surface-subtle)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--muted)]">
                  Ctrl+J
                </kbd>
              </div>
              <p className="text-[11px] text-[var(--muted)]">
                Powered by decoupled <code className="font-mono">agent-service</code> · read-only tools + HITL safety
              </p>
            </div>
          </div>
          <div className="flex items-center gap-1">
            {messages.length > 0 ? (
              <button
                type="button"
                onClick={() => setMessages([])}
                title="Clear conversation"
                className="rounded-lg p-1.5 text-[var(--muted)] hover:bg-[var(--surface-hover)] hover:text-[var(--ink)] cursor-pointer"
              >
                <Trash2 className="h-4 w-4" />
              </button>
            ) : null}
            <button
              type="button"
              onClick={onClose}
              aria-label="Close Jelly Copilot"
              className="rounded-lg p-1.5 text-[var(--muted)] hover:bg-[var(--surface-hover)] hover:text-[var(--ink)] cursor-pointer"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        {/* Persona Switcher & Live Context Pill */}
        <div className="space-y-2 border-b border-[var(--border)] bg-[var(--canvas)]/60 px-4 py-2.5">
          <div className="flex flex-wrap gap-1.5">
            {PERSONAS.map((p) => (
              <button
                key={p.id}
                type="button"
                onClick={() => setPersona(p.id)}
                className={cn(
                  'rounded-lg border px-2.5 py-1 text-xs font-medium transition-colors cursor-pointer',
                  persona === p.id
                    ? 'border-[var(--accent)] bg-[var(--accent)] text-white'
                    : 'border-[var(--border)] bg-[var(--surface)] text-[var(--muted)] hover:text-[var(--ink)]',
                )}
              >
                {p.label}
                <span className={cn('ml-1 text-[10px]', persona === p.id ? 'text-white/80' : 'text-[var(--subtle)]')}>
                  · {p.hint}
                </span>
              </button>
            ))}
          </div>
          <div className="flex items-center gap-1.5 text-[11px] text-[var(--muted)]">
            <Bot className="h-3.5 w-3.5 text-[var(--accent)] shrink-0" />
            <span className="truncate">
              {pageContext?.campaignName
                ? `Active context: Campaign #${pageContext.campaignId} · ${pageContext.campaignName} (${pageContext.campaignState ?? 'draft'})`
                : `Active route: ${pathname}`}
            </span>
          </div>
        </div>

        {/* Conversation Body */}
        <div ref={scrollRef} className="flex-1 overflow-y-auto px-4 py-4 space-y-3">
          {messages.length === 0 ? (
            <div className="space-y-3">
              <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-subtle)] p-3.5 text-xs leading-relaxed text-[var(--muted)]">
                <p className="font-semibold text-[var(--ink)]">Live Workspace Tools Ready</p>
                <p className="mt-1">
                  Jelly can inspect your email campaigns, outbound mail readiness, CRM accounts, investor pipeline,
                  company facts, and public VC websites. Any external send always pauses for your approval.
                </p>
              </div>
              <div className="space-y-1.5">
                <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--subtle)]">
                  Suggested for this screen
                </div>
                {quickPrompts.map((prompt) => (
                  <button
                    key={prompt}
                    type="button"
                    onClick={() => void sendGoal(prompt)}
                    className="block w-full rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2 text-left text-xs text-[var(--ink)] transition-colors hover:border-[var(--accent)] hover:bg-[var(--surface-hover)] cursor-pointer"
                  >
                    {prompt}
                  </button>
                ))}
              </div>
            </div>
          ) : null}

          {messages.map((m) => (
            <div key={m.id} className={cn('flex flex-col gap-1.5', m.role === 'user' ? 'items-end' : 'items-start')}>
              <div
                className={cn(
                  'max-w-[92%] rounded-2xl px-3.5 py-2.5 text-xs leading-relaxed whitespace-pre-wrap',
                  m.role === 'user'
                    ? 'bg-[var(--accent)] text-white'
                    : m.status === 'failed' || m.status === 'refused'
                      ? 'border border-rose-500/30 bg-rose-500/10 text-[var(--ink)]'
                      : 'border border-[var(--border)] bg-[var(--canvas)] text-[var(--ink)]',
                )}
              >
                {m.role === 'assistant' && m.persona ? (
                  <div className="mb-1 flex flex-wrap items-center gap-1.5 text-[10px] font-semibold uppercase tracking-wide text-[var(--muted)]">
                    <span>{m.persona}</span>
                    {m.skillUsed ? <span className="rounded bg-[var(--surface-subtle)] px-1.5 py-0.5">{m.skillUsed}</span> : null}
                    {m.model ? <span className="font-mono font-normal">{m.model}</span> : null}
                  </div>
                ) : null}
                <div>{m.text}</div>

                {/* HITL Approval Pause Banner */}
                {m.status === 'awaiting_approval' && m.proposedAction ? (
                  <div className="mt-2.5 rounded-xl border border-amber-500/40 bg-amber-500/10 p-2.5 text-[11px]">
                    <div className="flex items-center gap-1.5 font-semibold text-amber-700 dark:text-amber-300">
                      <ShieldAlert className="h-3.5 w-3.5" />
                      <span>Paused for Human Approval ({m.proposedAction.tool_name})</span>
                    </div>
                    <pre className="mt-1.5 max-h-36 overflow-auto rounded-lg bg-[var(--surface)] p-2 font-mono text-[10px] text-[var(--ink)]">
                      {JSON.stringify(m.proposedAction.arguments, null, 2)}
                    </pre>
                    <p className="mt-1 text-[10px] text-[var(--muted)]">
                      Nothing was sent. Review and approve from the Email Campaigns workflow to dispatch.
                    </p>
                  </div>
                ) : null}

                {/* Warnings */}
                {m.warnings && m.warnings.length > 0 ? (
                  <div className="mt-2 space-y-1">
                    {m.warnings.map((w, idx) => (
                      <div key={idx} className="flex items-start gap-1 text-[11px] text-amber-600 dark:text-amber-400">
                        <AlertTriangle className="mt-0.5 h-3 w-3 shrink-0" />
                        <span>{w}</span>
                      </div>
                    ))}
                  </div>
                ) : null}

                {/* Collapsible Tool Trace */}
                {m.toolTrace && m.toolTrace.length > 0 ? (
                  <div className="mt-2 border-t border-[var(--border)] pt-2">
                    <button
                      type="button"
                      onClick={() => setExpandedTraceId(expandedTraceId === m.id ? null : m.id)}
                      className="flex items-center gap-1 text-[11px] font-medium text-[var(--muted)] hover:text-[var(--ink)] cursor-pointer"
                    >
                      {expandedTraceId === m.id ? (
                        <ChevronDown className="h-3 w-3" />
                      ) : (
                        <ChevronRight className="h-3 w-3" />
                      )}
                      <Wrench className="h-3 w-3" />
                      <span>
                        {m.toolTrace.length} tool call{m.toolTrace.length === 1 ? '' : 's'}
                      </span>
                    </button>
                    {expandedTraceId === m.id ? (
                      <div className="mt-1.5 space-y-1">
                        {m.toolTrace.map((t, idx) => (
                          <div
                            key={idx}
                            className="flex items-center justify-between rounded-lg bg-[var(--surface)] px-2 py-1 font-mono text-[10px]"
                          >
                            <span className="flex items-center gap-1">
                              <CheckCircle2
                                className={cn('h-3 w-3', t.ok ? 'text-emerald-500' : 'text-rose-500')}
                              />
                              <span>{t.tool_name}</span>
                            </span>
                            <span className="tabular-nums text-[var(--muted)]">{t.duration_ms}ms</span>
                          </div>
                        ))}
                      </div>
                    ) : null}
                  </div>
                ) : null}
              </div>
            </div>
          ))}

          {sending ? (
            <div className="flex items-center gap-2 rounded-xl border border-[var(--border)] bg-[var(--canvas)] px-3 py-2 text-xs text-[var(--muted)]">
              <Loader2 className="h-3.5 w-3.5 animate-spin text-[var(--accent)]" />
              <span>Calling decoupled agent-service &amp; live workspace tools…</span>
            </div>
          ) : null}
        </div>

        {/* Input Composer */}
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void sendGoal(input);
          }}
          className="border-t border-[var(--border)] bg-[var(--surface)] p-3"
        >
          <div className="flex items-end gap-2">
            <textarea
              ref={inputRef}
              rows={2}
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey) {
                  e.preventDefault();
                  void sendGoal(input);
                }
              }}
              placeholder="Ask Jelly about campaigns, VCs, CRM contacts, or company facts…"
              className="flex-1 resize-none rounded-xl border border-[var(--border-strong)] bg-[var(--canvas)] px-3 py-2 text-xs text-[var(--ink)] placeholder:text-[var(--subtle)] focus:border-[var(--accent)] focus:outline-none"
            />
            <button
              type="submit"
              disabled={sending || !input.trim()}
              className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-[var(--accent)] text-white transition-opacity disabled:opacity-40 cursor-pointer"
              aria-label="Send message to Jelly"
            >
              <Send className="h-4 w-4" />
            </button>
          </div>
          <div className="mt-1.5 flex items-center justify-between text-[10px] text-[var(--subtle)]">
            <span>Enter to send · Shift+Enter for newline · Esc to close</span>
            <span>Read-only + HITL gated</span>
          </div>
        </form>
      </aside>
    </div>
  );
}
