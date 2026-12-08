import { useEffect, useRef, useState } from "react";
import { chatWithIssueAI } from "../api";
import { SeverityBadge } from "./ui";

const SUGGESTED_QUESTIONS = [
  "Explain this issue.",
  "Why does this problem occur?",
  "Explain the suggested fix.",
  "Is there another approach?",
  "How can I test this issue?",
];

function MessageContent({ content }) {
  const parts = String(content || "").split(/(```[\s\S]*?```)/g);
  return (
    <div style={{ display: "grid", gap: "8px" }}>
      {parts.map((part, idx) => {
        if (part.startsWith("```") && part.endsWith("```")) {
          const inner = part.slice(3, -3);
          const firstNewline = inner.indexOf("\n");
          const lang = firstNewline >= 0 ? inner.slice(0, firstNewline).trim() : "";
          const code = firstNewline >= 0 ? inner.slice(firstNewline + 1) : inner;
          return <CodeSnippet key={idx} lang={lang} code={code} />;
        }
        return (
          <div key={idx} style={{ whiteSpace: "pre-wrap", wordBreak: "break-word" }}>
            {part}
          </div>
        );
      })}
    </div>
  );
}

function CodeSnippet({ lang, code }) {
  const [copied, setCopied] = useState(false);
  async function handleCopy() {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
    }
  }
  return (
    <div className="chat-code-block">
      <div className="chat-code-head">
        <span>{lang || "code"}</span>
        <button type="button" className="btn btn-ghost btn-sm" onClick={handleCopy}>
          {copied ? "Copied" : "Copy"}
        </button>
      </div>
      <pre>
        <code>{code}</code>
      </pre>
    </div>
  );
}

export default function AIChatDrawer({ issue, onClose }) {
  const [messages, setMessages] = useState([
    {
      role: "model",
      content: `Ask follow-up questions about this ${issue.severity} finding${issue.file ? ` in ${issue.file}` : ""}.`,
    },
  ]);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
  const [failedQuestion, setFailedQuestion] = useState("");
  const messagesEndRef = useRef(null);
  const inputRef = useRef(null);

  useEffect(() => {
    const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    messagesEndRef.current?.scrollIntoView({ behavior: reduceMotion ? "auto" : "smooth" });
  }, [messages, loading]);

  useEffect(() => {
    inputRef.current?.focus();
    const onKeyDown = (e) => {
      if (e.key === "Escape") onClose();
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [onClose]);

  async function handleSend(textToSend, isRetry = false) {
    const question = (textToSend || input).trim();
    if (!question || loading) return;

    const history = messages
      .slice(1)
      .filter((m) => !m.isError)
      .slice(-6)
      .map(({ role, content }) => ({ role, content: content.slice(0, 4000) }));

    if (!isRetry) {
      setMessages((prev) => [...prev, { role: "user", content: question }]);
      setInput("");
    } else {
      setMessages((prev) => prev.filter((m) => !m.isError));
    }
    setFailedQuestion("");
    setLoading(true);

    try {
      const res = await chatWithIssueAI(issue.id, question, history);
      setMessages((prev) => [
        ...prev,
        { role: "model", content: res.response || "No response received." },
      ]);
    } catch (err) {
      setFailedQuestion(question);
      setMessages((prev) => [
        ...prev,
        {
          role: "model",
          isError: true,
          content: err.message || "Failed to communicate with AI.",
        },
      ]);
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="ai-chat-drawer-overlay" onClick={onClose}>
      <aside
        className="ai-chat-drawer"
        role="dialog"
        aria-modal="true"
        aria-labelledby="chat-drawer-title"
        onClick={(e) => e.stopPropagation()}
      >
        <header className="chat-drawer-header">
          <div style={{ display: "grid", gap: "6px", minWidth: 0 }}>
            <div style={{ display: "flex", alignItems: "center", gap: "6px", flexWrap: "wrap" }}>
              <SeverityBadge severity={issue.severity} />
              <span className="badge">{issue.category}</span>
              <span className="badge">{issue.line ? `Line ${issue.line}` : "File-level"}</span>
              {issue.validation_status && (
                <span className="badge">{issue.validation_status.replace(/_/g, " ")}</span>
              )}
            </div>
            <h2 id="chat-drawer-title" style={{ fontSize: "0.9375rem", fontWeight: 600 }}>
              {issue.problem}
            </h2>
          </div>
          <button type="button" className="btn btn-ghost btn-sm" onClick={onClose} aria-label="Close chat">
            ✕
          </button>
        </header>

        <div className="chat-chips-bar">
          {SUGGESTED_QUESTIONS.map((q) => (
            <button
              key={q}
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={() => handleSend(q)}
              disabled={loading}
            >
              {q}
            </button>
          ))}
        </div>

        <div className="chat-messages-container">
          {messages.map((m, idx) => (
            <div key={idx} className={`chat-message-row ${m.role === "user" ? "is-user" : "is-ai"}`}>
              <div className="chat-message-bubble">
                {m.isError ? (
                  <div style={{ display: "grid", gap: "8px" }}>
                    <span className="error-text">{m.content}</span>
                    {failedQuestion && (
                      <div>
                        <button
                          type="button"
                          className="btn btn-secondary btn-sm"
                          onClick={() => handleSend(failedQuestion, true)}
                        >
                          Retry
                        </button>
                      </div>
                    )}
                  </div>
                ) : (
                  <MessageContent content={m.content} />
                )}
              </div>
            </div>
          ))}
          {loading && (
            <div className="chat-message-row is-ai">
              <div className="chat-message-bubble">
                <span className="muted">Generating response…</span>
              </div>
            </div>
          )}
          <div ref={messagesEndRef} />
        </div>

        <footer className="chat-input-footer">
          <form
            className="chat-input-form"
            onSubmit={(e) => {
              e.preventDefault();
              handleSend();
            }}
          >
            <label htmlFor="chat-question-input" className="sr-only">
              Ask a question about this finding
            </label>
            <input
              id="chat-question-input"
              ref={inputRef}
              type="text"
              className="input chat-text-input"
              placeholder="Ask a question about this finding…"
              maxLength={4000}
              value={input}
              onChange={(e) => setInput(e.target.value)}
              disabled={loading}
            />
            <button
              type="submit"
              className="btn btn-primary"
              disabled={loading || !input.trim()}
            >
              Send
            </button>
          </form>
        </footer>
      </aside>
    </div>
  );
}
