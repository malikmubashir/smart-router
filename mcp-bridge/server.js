#!/usr/bin/env node
/**
 * ollama-bridge MCP server v2
 *
 * Task-aware Ollama delegation for Claude Code. Each tool has a crisp
 * description so Claude naturally chooses it for commodity work, keeping
 * premium tokens for judgment-heavy tasks.
 *
 * Models:
 *   - gemma4:e4b   (8B)   fast transformation, multilingual
 *   - gpt-oss:20b  (20B)  reasoning, structured extraction, longer summaries
 *
 * Env overrides:
 *   OLLAMA_URL           (default http://127.0.0.1:11434/v1)
 *   OLLAMA_FAST_MODEL    (default gemma4:e4b)
 *   OLLAMA_HEAVY_MODEL   (default gpt-oss:20b)
 */

import fetch from 'node-fetch';
import { stdin, stdout } from 'process';
import { createInterface } from 'readline';
import { appendFileSync, mkdirSync } from 'fs';
import { homedir } from 'os';
import { join, dirname } from 'path';

const OLLAMA_URL  = process.env.OLLAMA_URL        || 'http://127.0.0.1:11434/v1';
const FAST_MODEL  = process.env.OLLAMA_FAST_MODEL  || 'gemma4:e4b';
const HEAVY_MODEL = process.env.OLLAMA_HEAVY_MODEL || 'gpt-oss:20b';

const SERVER_NAME = 'ollama-bridge';
const SERVER_VERSION = '2.0.0';

const LOG_PATH = process.env.OLLAMA_BRIDGE_LOG
  || join(homedir(), '.claude', 'logs', 'ollama-bridge.log');

try { mkdirSync(dirname(LOG_PATH), { recursive: true }); } catch {}

function logCall(entry) {
  try {
    appendFileSync(LOG_PATH, JSON.stringify(entry) + '\n');
  } catch (e) {
    // never break the tool call because logging failed
    console.error('log write failed:', e.message);
  }
}

let pendingRequests = 0;
let stdinClosed = false;

const rl = createInterface({ input: stdin, output: undefined, terminal: false });

async function callOllama(model, messages, opts = {}) {
  const payload = {
    model,
    messages,
    stream: false,
    temperature: opts.temperature ?? 0.3,
    max_tokens: opts.max_tokens ?? 2048,
  };
  const resp = await fetch(`${OLLAMA_URL}/chat/completions`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!resp.ok) {
    const body = await resp.text().catch(() => '');
    throw new Error(`Ollama ${resp.status}: ${body.slice(0, 300)}`);
  }
  const data = await resp.json();
  return data.choices?.[0]?.message?.content || '';
}

function send(id, result) {
  stdout.write(JSON.stringify({ jsonrpc: '2.0', id, result }) + '\n');
}
function sendError(id, code, message) {
  stdout.write(JSON.stringify({ jsonrpc: '2.0', id, error: { code, message } }) + '\n');
}

// ─── Tool definitions ────────────────────────────────────────────────────────

const TOOLS = [
  {
    name: 'ollama_summarize',
    description: 'Summarize text using a local Ollama model (free, private, offline-capable). Best for meeting notes, transcripts, long emails, articles, internal documents where polish is not critical. Prefer this over premium models when the input is factual and the output is for personal consumption, first drafts, or internal notes. Supports English, French, Urdu.',
    inputSchema: {
      type: 'object',
      properties: {
        text:      { type: 'string',  description: 'Text to summarize' },
        style:     { type: 'string',  description: 'Optional style: "bullet points", "one paragraph", "executive summary", "tldr"' },
        max_words: { type: 'integer', description: 'Approximate target length (default 150)' },
      },
      required: ['text'],
    },
  },
  {
    name: 'ollama_translate',
    description: 'Translate text between English, French, Urdu, Arabic, German, Spanish, Italian using a local Ollama model. Use for routine translation (emails, notes, chat messages, documentation). Do NOT use for legal contracts, sworn translations, or literary/poetic work, which need Claude or a human reviewer.',
    inputSchema: {
      type: 'object',
      properties: {
        text:            { type: 'string', description: 'Source text' },
        target_language: { type: 'string', description: 'Target language (e.g. "French", "Urdu", "English")' },
        register:        { type: 'string', description: 'Optional register: "formal", "informal", "technical"' },
      },
      required: ['text', 'target_language'],
    },
  },
  {
    name: 'ollama_extract',
    description: 'Extract structured JSON from unstructured text: emails, dates, names, amounts, action items, decisions, deadlines. Use for parsing transcripts, emails, or documents into records. Routes to the heavier local model for better JSON adherence. Returns JSON only.',
    inputSchema: {
      type: 'object',
      properties: {
        text:   { type: 'string', description: 'Source text' },
        schema: { type: 'string', description: 'Description of desired JSON fields. Example: "action_items: list of {owner, task, due}"' },
      },
      required: ['text', 'schema'],
    },
  },
  {
    name: 'ollama_format',
    description: 'Mechanically reformat text: convert to markdown, fix indentation, prose to bullets, bullets to table, normalize headings. Use for any "clean up and reformat this" task. Does not change meaning.',
    inputSchema: {
      type: 'object',
      properties: {
        text:          { type: 'string', description: 'Text to reformat' },
        target_format: { type: 'string', description: '"markdown", "bullets", "table", "numbered list", "plain text"' },
      },
      required: ['text', 'target_format'],
    },
  },
  {
    name: 'ollama_rewrite',
    description: 'Rewrite text in a different voice, register, or length. Use for shortening, expanding, changing tone (formal to casual), rephrasing, or adjusting for audience. Keeps core meaning. Multilingual.',
    inputSchema: {
      type: 'object',
      properties: {
        text:        { type: 'string', description: 'Text to rewrite' },
        instruction: { type: 'string', description: 'Change to apply. Example: "make it 50% shorter", "more formal", "for a board audience"' },
      },
      required: ['text', 'instruction'],
    },
  },
  {
    name: 'ollama_proofread',
    description: 'Correct grammar, spelling, punctuation, and awkward phrasing. Preserves voice and structure. English and French. Returns the corrected text, then "---", then a short list of notable changes.',
    inputSchema: {
      type: 'object',
      properties: {
        text:     { type: 'string', description: 'Text to proofread' },
        language: { type: 'string', description: '"English" or "French" (default English)' },
      },
      required: ['text'],
    },
  },
  {
    name: 'ollama_generate',
    description: 'General-purpose Ollama call. Prefer the specific tools above. Use only when no specific tool fits: freeform transformation, experimentation, or system-prompt-driven work.',
    inputSchema: {
      type: 'object',
      properties: {
        prompt:     { type: 'string', description: 'User prompt' },
        system:     { type: 'string', description: 'Optional system prompt' },
        model_tier: { type: 'string', enum: ['fast', 'heavy'], description: '"fast" (gemma4:e4b) or "heavy" (gpt-oss:20b). Default fast.' },
      },
      required: ['prompt'],
    },
  },
];

// ─── Tool runners ────────────────────────────────────────────────────────────

async function runTool(name, args) {
  switch (name) {
    case 'ollama_summarize': {
      const style = args.style || 'bullet points';
      const maxw  = args.max_words || 150;
      const sys = `You are a precise summarizer. Produce a ${style} summary of roughly ${maxw} words. Preserve concrete facts, names, numbers, and dates. Drop filler. Match the source language.`;
      return await callOllama(HEAVY_MODEL, [
        { role: 'system', content: sys },
        { role: 'user',   content: args.text },
      ], { temperature: 0.2, max_tokens: Math.max(512, maxw * 4) });
    }
    case 'ollama_translate': {
      const register = args.register || 'formal';
      const sys = `You are a professional translator. Translate the user's text into ${args.target_language}. Use a ${register} register. Preserve names, numbers, technical terms. Return only the translation, no preamble.`;
      return await callOllama(FAST_MODEL, [
        { role: 'system', content: sys },
        { role: 'user',   content: args.text },
      ], { temperature: 0.2, max_tokens: 3000 });
    }
    case 'ollama_extract': {
      const sys = `You extract structured JSON from text. Output ONLY valid JSON, no markdown fences, no commentary. Schema: ${args.schema}. If a field is unknown, use null.`;
      return await callOllama(HEAVY_MODEL, [
        { role: 'system', content: sys },
        { role: 'user',   content: args.text },
      ], { temperature: 0.1, max_tokens: 2048 });
    }
    case 'ollama_format': {
      const sys = `You reformat text into the target format. Do not change meaning, tone, or facts. Target format: ${args.target_format}. Return only the reformatted text.`;
      return await callOllama(FAST_MODEL, [
        { role: 'system', content: sys },
        { role: 'user',   content: args.text },
      ], { temperature: 0.1, max_tokens: 3000 });
    }
    case 'ollama_rewrite': {
      const sys = `You rewrite text per the user's instruction while preserving core meaning and language. Return only the rewritten text.`;
      const user = `Instruction: ${args.instruction}\n\nText:\n${args.text}`;
      return await callOllama(FAST_MODEL, [
        { role: 'system', content: sys },
        { role: 'user',   content: user },
      ], { temperature: 0.3, max_tokens: 3000 });
    }
    case 'ollama_proofread': {
      const lang = args.language || 'English';
      const sys = `You are a proofreader for ${lang}. Correct grammar, spelling, punctuation, and awkward phrasing. Preserve voice and structure. Return the corrected text, then a line "---", then a short list of notable changes.`;
      return await callOllama(FAST_MODEL, [
        { role: 'system', content: sys },
        { role: 'user',   content: args.text },
      ], { temperature: 0.2, max_tokens: 3000 });
    }
    case 'ollama_generate': {
      const model = args.model_tier === 'heavy' ? HEAVY_MODEL : FAST_MODEL;
      const msgs = [];
      if (args.system) msgs.push({ role: 'system', content: args.system });
      msgs.push({ role: 'user', content: args.prompt });
      return await callOllama(model, msgs, { temperature: 0.5, max_tokens: 3000 });
    }
    // backward compat with v1
    case 'generate': {
      const msgs = [];
      if (args.systemPrompt) msgs.push({ role: 'system', content: args.systemPrompt });
      msgs.push({ role: 'user', content: args.prompt });
      return await callOllama(FAST_MODEL, msgs, { temperature: 0.7, max_tokens: 3000 });
    }
    default:
      throw new Error(`Unknown tool: ${name}`);
  }
}

// ─── JSON-RPC dispatch ───────────────────────────────────────────────────────

async function handleMessage(msg) {
  const { id, method, params } = msg;
  try {
    switch (method) {
      case 'initialize':
        return send(id, {
          protocolVersion: '2024-11-05',
          capabilities: { tools: {} },
          serverInfo: { name: SERVER_NAME, version: SERVER_VERSION },
        });
      case 'tools/list':
        return send(id, { tools: TOOLS });
      case 'tools/call': {
        const { name, arguments: args } = params || {};
        const started = Date.now();
        const inChars = JSON.stringify(args || {}).length;
        let text = '';
        let status = 'ok';
        let err;
        try {
          text = await runTool(name, args || {});
        } catch (e) {
          status = 'error';
          err = e.message || String(e);
          throw e;
        } finally {
          logCall({
            ts: new Date().toISOString(),
            tool: name,
            model: name === 'ollama_summarize' || name === 'ollama_extract' ? HEAVY_MODEL
                 : name === 'ollama_generate' ? (args?.model_tier === 'heavy' ? HEAVY_MODEL : FAST_MODEL)
                 : FAST_MODEL,
            duration_ms: Date.now() - started,
            input_chars: inChars,
            output_chars: text.length,
            status,
            error: err,
          });
        }
        return send(id, { content: [{ type: 'text', text }] });
      }
      case 'notifications/initialized':
        return; // no-op
      default:
        return sendError(id, -32601, `Method not found: ${method}`);
    }
  } catch (e) {
    return sendError(id, -32603, e.message || String(e));
  }
}

rl.on('line', async (line) => {
  const trimmed = line.trim();
  if (!trimmed) return;
  let msg;
  try { msg = JSON.parse(trimmed); } catch (e) {
    console.error('parse error:', e.message);
    return;
  }
  pendingRequests++;
  try { await handleMessage(msg); } finally {
    pendingRequests--;
    if (stdinClosed && pendingRequests === 0) process.exit(0);
  }
});

rl.on('close', () => {
  stdinClosed = true;
  if (pendingRequests === 0) process.exit(0);
});

process.on('error', (e) => { console.error('process error:', e); process.exit(1); });
