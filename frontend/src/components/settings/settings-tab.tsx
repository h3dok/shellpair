"use client";

import {
  Brain,
  Check,
  Copy,
  KeyRound,
  Network,
  Pencil,
  Plug,
  Plus,
  Server,
  Sparkles,
  Trash2,
  UserRound,
} from "lucide-react";
import { type FormEvent, Fragment, useState } from "react";

import { ConfirmDialog, LoginDialog, SshKeyDialog } from "@/components/inventory/dialogs";
import { McpSection } from "@/components/settings/mcp-section";
import { MemoryEditor } from "@/components/settings/memory-editor";
import { WgClientSection } from "@/components/settings/wg-client";
import { WgServerSection } from "@/components/settings/wg-server";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Spinner } from "@/components/ui/spinner";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { copyText } from "@/components/workspace/copied-notice";
import {
  type KeyProvider,
  useApiKey,
  useChatGpt,
  useLocalModels,
  useSetApiKey,
  useSetChatGpt,
  useSetLocalModels,
  useStartChatGpt,
} from "@/lib/agent";
import {
  type Credential,
  type SshKey,
  inventoryApi,
  useCredentials,
  useSshKeys,
} from "@/lib/inventory";

const GROUPS = [
  {
    label: "Agent",
    sections: [
      { id: "models", label: "Models", icon: Sparkles, Content: ModelsSection },
      { id: "memory", label: "Memory", icon: Brain, Content: MemorySection },
    ],
  },
  {
    label: "VPN",
    sections: [
      { id: "wg-server", label: "WG Server", icon: Server, Content: WgServerSection },
      { id: "wg-client", label: "WG Client", icon: Network, Content: WgClientSection },
    ],
  },
  {
    label: "SSH",
    sections: [
      { id: "logins", label: "Logins", icon: UserRound, Content: LoginsSection },
      { id: "ssh-keys", label: "SSH keys", icon: KeyRound, Content: SshKeysSection },
    ],
  },
  {
    label: "Integrations",
    sections: [{ id: "mcp", label: "MCP servers", icon: Plug, Content: McpSection }],
  },
];
const SECTIONS = GROUPS.flatMap((group) => group.sections);

/** Settings: a grouped menu on the left, the chosen section on the right. */
export function SettingsTab() {
  return (
    <Tabs
      defaultValue={SECTIONS[0].id}
      orientation="vertical"
      className="mx-auto h-full w-full max-w-7xl gap-8 px-6"
    >
      <TabsList className="w-48 shrink-0 gap-0.5 bg-transparent p-0 py-6 group-data-vertical/tabs:h-fit">
        {GROUPS.map((group) => (
          <Fragment key={group.label}>
            <div className="w-full px-2.5 pt-4 pb-1 text-left text-xs font-medium text-muted-foreground first:pt-0">
              {group.label}
            </div>
            {group.sections.map(({ id, label, icon: Icon }) => (
              <TabsTrigger
                key={id}
                value={id}
                className="h-auto flex-none cursor-pointer px-2.5 py-1.5 data-active:bg-muted data-active:shadow-none dark:data-active:border-transparent dark:data-active:bg-muted"
              >
                <Icon /> {label}
              </TabsTrigger>
            ))}
          </Fragment>
        ))}
      </TabsList>
      {SECTIONS.map(({ id, Content }) => (
        // Kept mounted while hidden, so a half-written text survives switching sections.
        <TabsContent key={id} value={id} keepMounted className="min-w-0 overflow-y-auto">
          <div className="px-1 py-6">
            <Content />
          </div>
        </TabsContent>
      ))}
    </Tabs>
  );
}

function MemorySection() {
  return (
    <section className="grid gap-3" aria-labelledby="memory-title">
      <div>
        <h2 id="memory-title" className="font-medium">
          Standing notes
        </h2>
        <p className="text-sm text-muted-foreground">
          What the agent remembers across sessions: how to address you, your preferences and
          conventions, facts about your environment that are not about one host. The text goes into
          every conversation. The agent adds entries when you ask it to remember something, and you
          can edit the text yourself. No secrets here.
        </p>
      </div>
      <MemoryEditor />
    </section>
  );
}

/** Where the agent's models come from; the chat's picker lists the models of all of them. */
function ModelsSection() {
  return (
    <div className="grid gap-8">
      <ApiKeySection
        provider="anthropic"
        title="Anthropic API key"
        description="Claude, with your own key from the Claude Console; usage is billed to that account."
        placeholder="sk-ant-…"
      />
      <ApiKeySection
        provider="openai"
        title="OpenAI API key"
        description="GPT models, with your own key from the OpenAI Platform; usage is billed to that account."
        placeholder="sk-…"
      />
      <ChatGptSection />
      <LocalModelsSection />
    </div>
  );
}

function ChatGptSection() {
  const chatGpt = useChatGpt();
  const start = useStartChatGpt();
  const setChatGpt = useSetChatGpt();
  const [address, setAddress] = useState("");
  const [removing, setRemoving] = useState(false);
  const signedIn = chatGpt.data?.signed_in ?? false;

  const begin = () => {
    setChatGpt.reset();
    setAddress("");
    start.mutate(undefined, {
      onSuccess: ({ url }) => window.open(url, "_blank", "noopener"),
    });
  };
  const finish = (e: FormEvent) => {
    e.preventDefault();
    setChatGpt.mutate(address.trim(), {
      onSuccess: () => {
        setAddress("");
        start.reset();
      },
    });
  };
  const detail = (setChatGpt.error as { body?: { detail?: string } } | null)?.body?.detail;

  return (
    <section className="grid gap-3" aria-labelledby="chatgpt-title">
      <div>
        <h2 id="chatgpt-title" className="font-medium">
          ChatGPT plan
        </h2>
        <p className="text-sm text-muted-foreground">
          GPT models on your ChatGPT subscription, without an API key. The agent uses the limits of
          your plan, which other apps signed in with it share.
        </p>
      </div>
      {chatGpt.isError && <p className="text-sm text-destructive">Failed to load the state.</p>}
      {signedIn && (
        <p className="flex items-center gap-2 text-sm">
          <UserRound className="size-4 shrink-0 text-muted-foreground" />
          <span>Signed in</span>
          <span className="flex-1" />
          <Button
            size="xs"
            variant="outline"
            disabled={setChatGpt.isPending}
            onClick={() => setRemoving(true)}
          >
            Sign out
          </Button>
        </p>
      )}
      {chatGpt.data && !signedIn && (
        <Button
          size="sm"
          variant="outline"
          className="justify-self-start"
          disabled={start.isPending}
          onClick={begin}
        >
          {start.isPending && <Spinner />}
          Continue with ChatGPT
        </Button>
      )}
      {start.isError && (
        <p role="alert" className="text-sm text-destructive">
          The sign-in could not be started.
        </p>
      )}
      {!signedIn && start.data && (
        <>
          <p className="text-sm text-muted-foreground">
            Sign in on{" "}
            <a href={start.data.url} target="_blank" rel="noreferrer" className="underline">
              the page that opened
            </a>{" "}
            and allow the use of your plan. The browser then goes to an address at{" "}
            <code>127.0.0.1</code> that does not load: that is expected. Copy that address from the
            address bar and paste it here.
          </p>
          <form className="flex gap-2" onSubmit={finish}>
            <Input
              autoComplete="off"
              spellCheck={false}
              className="font-mono"
              aria-label="Address of the page after the sign-in"
              placeholder="http://127.0.0.1:1455/auth/callback?…"
              value={address}
              readOnly={setChatGpt.isPending}
              onChange={(e) => setAddress(e.target.value)}
            />
            <Button type="submit" size="sm" disabled={!address.trim() || setChatGpt.isPending}>
              {setChatGpt.isPending && <Spinner />}
              {setChatGpt.isPending ? "Signing in…" : "Finish"}
            </Button>
          </form>
        </>
      )}
      {setChatGpt.isError && (
        <p role="alert" className="text-sm text-destructive">
          {detail ?? "That did not work. Try again."}
        </p>
      )}
      {removing && (
        <ConfirmDialog
          title="Sign out of ChatGPT?"
          description="The models of your plan are not available until you sign in again."
          confirmLabel="Sign out"
          onConfirm={() => setChatGpt.mutateAsync(null)}
          onClose={() => setRemoving(false)}
        />
      )}
    </section>
  );
}

function LocalModelsSection() {
  const local = useLocalModels();
  const setLocal = useSetLocalModels();
  const [draft, setDraft] = useState<string | null>(null);
  const saved = local.data?.url ?? "";
  const value = draft ?? saved;
  const [key, setKey] = useState("");
  const hint = local.data?.key_hint ?? "";
  const moved = value.trim() !== saved;

  const save = (e: FormEvent) => {
    e.preventDefault();
    setLocal.mutate(
      { url: value.trim(), ...(key.trim() && { api_key: key.trim() }) },
      {
        onSuccess: () => {
          setDraft(null);
          setKey("");
        },
      },
    );
  };

  return (
    <section className="grid gap-3" aria-labelledby="local-models-title">
      <div>
        <h2 id="local-models-title" className="font-medium">
          OpenAI-compatible server
        </h2>
        <p className="text-sm text-muted-foreground">
          Your own Ollama or vLLM, or a service such as OpenRouter
          (<code>https://openrouter.ai/api/v1</code>) with its API key. What the agent reads on hosts
          is sent to this server. The key is stored encrypted and is never shown again.
        </p>
        <p className="mt-2 text-sm text-muted-foreground">
          For a server on this machine: ShellPair runs in a
          container, so <code>localhost</code> is not this machine: use its network address, and let
          Ollama listen on it (<code>OLLAMA_HOST=0.0.0.0</code>). The model must support tools and
          needs a large context (<code>OLLAMA_CONTEXT_LENGTH</code>, 32768 or more). There is no
          built-in web search: for that, add a search server in MCP servers. Clear the field to
          remove the server.
        </p>
      </div>
      {local.isError && <p className="text-sm text-destructive">Failed to load the address.</p>}
      {hint && (
        <p className="flex items-center gap-2 text-sm">
          <KeyRound className="size-4 shrink-0 text-muted-foreground" />
          <span>Key saved</span>
          <span className="font-mono text-xs text-muted-foreground">{hint}</span>
          <span className="flex-1" />
          <Button
            size="xs"
            variant="outline"
            disabled={setLocal.isPending}
            onClick={() => setLocal.mutate({ url: saved, api_key: "" })}
          >
            <Trash2 /> Remove
          </Button>
        </p>
      )}
      <form className="flex gap-2" onSubmit={save}>
        <Input
          autoComplete="off"
          spellCheck={false}
          className="font-mono"
          aria-label="Address of the OpenAI-compatible server"
          placeholder="http://192.168.1.10:11434"
          value={value}
          onChange={(e) => setDraft(e.target.value)}
        />
        <Input
          type="password"
          autoComplete="off"
          spellCheck={false}
          className="font-mono"
          aria-label="API key of the server"
          placeholder={hint && !moved ? "Paste a new key to replace it" : "API key, if it needs one"}
          value={key}
          onChange={(e) => setKey(e.target.value)}
        />
        <Button
          type="submit"
          size="sm"
          disabled={
            !local.data || (!moved && !key.trim()) || (!value.trim() && !saved) || setLocal.isPending
          }
        >
          Save
        </Button>
      </form>
      {hint && moved && !key.trim() && (
        <p className="text-sm text-muted-foreground">
          The saved key belongs to the old address and will be removed.
        </p>
      )}
      {setLocal.isError && (
        <p role="alert" className="text-sm text-destructive">
          Not saved. Enter the address like http://192.168.1.10:11434 and the key without spaces.
        </p>
      )}
    </section>
  );
}

function ApiKeySection({
  provider,
  title,
  description,
  placeholder,
}: {
  provider: KeyProvider;
  title: string;
  description: string;
  placeholder: string;
}) {
  const titleId = `${provider}-key-title`;
  const apiKey = useApiKey(provider);
  const setApiKey = useSetApiKey(provider);
  const [value, setValue] = useState("");
  const [removing, setRemoving] = useState(false);
  const configured = apiKey.data?.configured ?? false;

  const save = (e: FormEvent) => {
    e.preventDefault();
    if (value.trim()) setApiKey.mutate(value.trim(), { onSuccess: () => setValue("") });
  };

  return (
    <section className="grid gap-3" aria-labelledby={titleId}>
      <div>
        <h2 id={titleId} className="font-medium">
          {title}
        </h2>
        <p className="text-sm text-muted-foreground">
          {description} The key is stored encrypted and is never shown again.
        </p>
      </div>

      {apiKey.isError && <p className="text-sm text-destructive">Failed to load the key state.</p>}
      {apiKey.data && (
        <p className="flex items-center gap-2 text-sm">
          <KeyRound className="size-4 shrink-0 text-muted-foreground" />
          {configured ? (
            <>
              <span>Key saved</span>
              <span className="font-mono text-xs text-muted-foreground">{apiKey.data.hint}</span>
              <span className="flex-1" />
              <Button
                size="xs"
                variant="outline"
                disabled={setApiKey.isPending}
                onClick={() => setRemoving(true)}
              >
                <Trash2 /> Remove
              </Button>
            </>
          ) : (
            <span className="text-muted-foreground">No key saved.</span>
          )}
        </p>
      )}

      {/* A saved key is changed by removing it first. */}
      {apiKey.data && !configured && (
        <>
          <form className="flex gap-2" onSubmit={save}>
            <Input
              type="password"
              autoComplete="off"
              spellCheck={false}
              className="font-mono"
              aria-label={title}
              placeholder={placeholder}
              value={value}
              onChange={(e) => setValue(e.target.value)}
            />
            <Button type="submit" size="sm" disabled={!value.trim() || setApiKey.isPending}>
              Save
            </Button>
          </form>
          {setApiKey.isError && (
            <p role="alert" className="text-sm text-destructive">
              The key was not saved. Paste it as one line, without spaces.
            </p>
          )}
        </>
      )}

      {removing && (
        <ConfirmDialog
          title={`Remove the ${title}?`}
          description="Its models are not available until you save a key again."
          confirmLabel="Remove"
          onConfirm={() => setApiKey.mutateAsync(null)}
          onClose={() => setRemoving(false)}
        />
      )}
    </section>
  );
}

function LoginsSection() {
  const logins = useCredentials();
  const [editing, setEditing] = useState<Credential | "new" | null>(null);
  const [deleting, setDeleting] = useState<Credential | null>(null);

  return (
    <section className="grid gap-3" aria-labelledby="logins-title">
      <div className="flex items-start gap-3">
        <div className="flex-1">
          <h2 id="logins-title" className="font-medium">
            Logins
          </h2>
          <p className="text-sm text-muted-foreground">
            A user name with a password or an SSH key. Create it once and pick it for as many hosts
            as you like; change the password here and every host that uses it follows.
          </p>
        </div>
        <Button size="sm" onClick={() => setEditing("new")}>
          <Plus /> New login
        </Button>
      </div>

      {logins.isPending && <p className="text-sm text-muted-foreground">Loading…</p>}
      {logins.isError && <p className="text-sm text-destructive">Failed to load logins.</p>}
      {logins.data?.length === 0 && (
        <p className="rounded-lg border border-dashed px-4 py-6 text-center text-sm text-muted-foreground">
          No logins yet. Add one here or while creating a host.
        </p>
      )}
      <ul className="grid gap-2">
        {logins.data?.map((login) => (
          <li key={login.id} className="flex items-center gap-2 rounded-lg border p-3">
            <UserRound className="size-4 shrink-0 text-muted-foreground" />
            <span className="font-medium">{login.username}</span>
            <span className="font-mono text-xs text-muted-foreground">
              {login.auth_type === "key" ? `key ${login.ssh_key_name}` : login.secret_hint}
            </span>
            <span className="text-xs text-muted-foreground">
              {login.host_count > 0 ? `used by ${login.host_count} host(s)` : "unused"}
            </span>
            <span className="flex-1" />
            <Button
              size="icon-sm"
              variant="ghost"
              aria-label={`Edit ${login.username}`}
              title="Edit"
              onClick={() => setEditing(login)}
            >
              <Pencil />
            </Button>
            <Button
              size="icon-sm"
              variant="ghost"
              aria-label={`Delete ${login.username}`}
              title="Delete"
              onClick={() => setDeleting(login)}
            >
              <Trash2 />
            </Button>
          </li>
        ))}
      </ul>

      {editing && (
        <LoginDialog login={editing === "new" ? undefined : editing} onClose={() => setEditing(null)} />
      )}
      {deleting && (
        <ConfirmDialog
          title={`Delete login ${deleting.username}?`}
          description={
            deleting.host_count > 0
              ? `${deleting.host_count} host(s) use it and will be left without access until you pick another login.`
              : "The saved password or key reference is removed."
          }
          confirmLabel="Delete"
          onConfirm={() => inventoryApi.remove("credentials", deleting.id)}
          onClose={() => setDeleting(null)}
        />
      )}
    </section>
  );
}

function SshKeysSection() {
  const keys = useSshKeys();
  const [adding, setAdding] = useState(false);
  const [deleting, setDeleting] = useState<SshKey | null>(null);

  return (
    <section className="grid gap-3" aria-labelledby="ssh-keys-title">
      <div className="flex items-start gap-3">
        <div className="flex-1">
          <h2 id="ssh-keys-title" className="font-medium">
            SSH keys
          </h2>
          <p className="text-sm text-muted-foreground">
            Generate a key here, add its public half to <code>~/.ssh/authorized_keys</code> on your
            servers, then pick it as the login of a host. The private half stays in the backend,
            encrypted.
          </p>
        </div>
        <Button size="sm" onClick={() => setAdding(true)}>
          <Plus /> New key
        </Button>
      </div>

      {keys.isPending && <p className="text-sm text-muted-foreground">Loading…</p>}
      {keys.isError && <p className="text-sm text-destructive">Failed to load keys.</p>}
      {keys.data?.length === 0 && (
        <p className="rounded-lg border border-dashed px-4 py-6 text-center text-sm text-muted-foreground">
          No keys yet. Generate one, or import a key you already use.
        </p>
      )}
      <ul className="grid gap-3">
        {keys.data?.map((key) => (
          <KeyCard key={key.id} sshKey={key} onDelete={() => setDeleting(key)} />
        ))}
      </ul>

      {adding && <SshKeyDialog onClose={() => setAdding(false)} />}
      {deleting && (
        <ConfirmDialog
          title={`Delete key ${deleting.name}?`}
          description={
            deleting.credential_count > 0
              ? `${deleting.credential_count} credential(s) use this key. Switch them to another login first, or the deletion is refused.`
              : "Remove the public key from your servers' authorized_keys as well."
          }
          confirmLabel="Delete"
          onConfirm={() => inventoryApi.remove("ssh-keys", deleting.id)}
          onClose={() => setDeleting(null)}
        />
      )}
    </section>
  );
}

function KeyCard({ sshKey, onDelete }: { sshKey: SshKey; onDelete: () => void }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    // Also over plain http, where `navigator.clipboard` does not exist (`copyText` falls back).
    if (!(await copyText(sshKey.public_key))) return; // the key is selectable in the box below
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  };

  return (
    <li className="grid gap-2 rounded-lg border p-3">
      <div className="flex items-center gap-2">
        <KeyRound className="size-4 shrink-0 text-muted-foreground" />
        <span className="font-medium">{sshKey.name}</span>
        <span className="text-xs text-muted-foreground">
          {sshKey.credential_count > 0 ? `used by ${sshKey.credential_count} login(s)` : "unused"}
        </span>
        <span className="flex-1" />
        <Button size="xs" variant="outline" onClick={copy}>
          {copied ? <Check /> : <Copy />} {copied ? "Copied" : "Copy public key"}
        </Button>
        <Button
          size="icon-sm"
          variant="ghost"
          aria-label={`Delete ${sshKey.name}`}
          title="Delete"
          onClick={onDelete}
        >
          <Trash2 />
        </Button>
      </div>
      <p className="font-mono text-xs text-muted-foreground">{sshKey.fingerprint}</p>
      <pre className="overflow-x-auto rounded-md bg-muted px-2 py-1.5 font-mono text-xs break-all whitespace-pre-wrap select-all">
        {sshKey.public_key}
      </pre>
    </li>
  );
}
