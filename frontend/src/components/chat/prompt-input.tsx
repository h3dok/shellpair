"use client";

import type { FileUIPart } from "ai";
import { ArrowUpIcon, PlusIcon, SquareIcon, XIcon } from "lucide-react";
import { type ReactNode, type RefObject, useRef, useState } from "react";

import {
  Attachment,
  AttachmentAction,
  AttachmentActions,
  AttachmentMedia,
} from "@/components/ui/attachment";
import {
  InputGroup,
  InputGroupAddon,
  InputGroupButton,
  InputGroupTextarea,
} from "@/components/ui/input-group";
import { MarkdownBackdrop } from "@/components/chat/markdown-highlight";
import { RunbookMenu, useRunbookMenu } from "@/components/chat/runbook-menu";
import { Spinner } from "@/components/ui/spinner";
import {
  ALLOWED_IMAGE_TYPES,
  MAX_IMAGES,
  type PreparedImage,
  isImageFile,
  prepareImage,
} from "@/lib/images";

type Props = {
  value: string;
  onChange: (value: string) => void;
  /** The agent is answering: a stop button appears; a message can still be sent (it is queued). */
  busy: boolean;
  /** Sending is not possible now (the agent answers on another device); the field stays usable. */
  blocked?: boolean;
  onSend: (text: string, files: FileUIPart[]) => void;
  onStop: () => void;
  textareaRef?: RefObject<HTMLTextAreaElement | null>;
  /** Shown above the field, e.g. the hosts of the session. */
  header?: ReactNode;
  /** Shown in a thin row under the field, on the left, e.g. the model menus. */
  children?: ReactNode;
  /** Shown in the thin row under the field, on the right, e.g. the context meter. */
  trailing?: ReactNode;
};

/**
 * The message field: only what the operator types or pastes (text, images, downsized before they
 * are sent), a send button and, while the agent works, a stop button. What the agent is given
 * (hosts, notes, files) is listed above the field (`header`), never inside it.
 */
export function PromptInput({
  value,
  onChange,
  busy,
  blocked = false,
  onSend,
  onStop,
  textareaRef,
  header,
  children,
  trailing,
}: Props) {
  const formRef = useRef<HTMLFormElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const [images, setImages] = useState<PreparedImage[]>([]);
  const [imageError, setImageError] = useState<string | null>(null);
  const [preparing, setPreparing] = useState(0);
  const canSend =
    (value.trim().length > 0 || images.length > 0) && preparing === 0 && !blocked;

  const addImages = async (files: File[]) => {
    setImageError(null);
    const room = MAX_IMAGES - images.length;
    if (files.length > room) setImageError(`At most ${MAX_IMAGES} images per message.`);
    setPreparing((n) => n + 1);
    try {
      const prepared: PreparedImage[] = [];
      for (const file of files.slice(0, Math.max(room, 0))) {
        try {
          prepared.push(await prepareImage(file));
        } catch (e) {
          setImageError(e instanceof Error ? e.message : "Could not add the image.");
        }
      }
      setImages((current) => [...current, ...prepared].slice(0, MAX_IMAGES));
    } finally {
      setPreparing((n) => n - 1);
    }
  };

  const { open: menuOpen, onKeyDown: menuKey, ...menu } = useRunbookMenu(value, onChange);

  const submit = () => {
    if (!canSend) return;
    const text = value.trim() || "See the attached image.";
    onSend(
      text,
      images.map(({ filename, mediaType, url }) => ({ type: "file", filename, mediaType, url })),
    );
    setImages([]);
    setImageError(null);
  };

  return (
    <form
      ref={formRef}
      className="flex flex-col gap-1.5"
      onSubmit={(e) => {
        e.preventDefault();
        submit();
      }}
    >
      <input
        ref={fileRef}
        type="file"
        accept={ALLOWED_IMAGE_TYPES.join(",")}
        multiple
        className="sr-only"
        tabIndex={-1}
        aria-hidden
        onChange={(e) => {
          const files = [...(e.target.files ?? [])];
          e.target.value = "";
          if (files.length > 0) void addImages(files);
        }}
      />
      {header}
      {/* The runbook menu (a `/` typed first) opens above the field. */}
      <div className="relative">
      {menuOpen && <RunbookMenu {...menu} />}
      {/* A disabled send button must not make the whole field look disabled. */}
      <InputGroup className="h-auto dark:bg-input/50 has-disabled:bg-transparent has-disabled:opacity-100 has-[[data-slot=input-group-control]:focus-visible]:border-input has-[[data-slot=input-group-control]:focus-visible]:ring-0 dark:has-disabled:bg-input/50">
        {(images.length > 0 || preparing > 0 || imageError) && (
          <InputGroupAddon align="block-start" className="flex-col items-stretch gap-1">
            {(images.length > 0 || preparing > 0) && (
              <div className="flex flex-wrap gap-1" aria-label="Attached images">
                {images.map((img) => (
                  <Attachment
                    key={img.id}
                    orientation="vertical"
                    className="w-20 border-0 bg-transparent has-data-[slot=attachment-media]:p-0"
                    title={img.filename}
                  >
                    <AttachmentMedia variant="image">
                      {/* eslint-disable-next-line @next/next/no-img-element -- local data: URL preview */}
                      <img src={img.url} alt={img.filename} />
                    </AttachmentMedia>
                    <AttachmentActions className="group-data-[orientation=vertical]/attachment:top-1 group-data-[orientation=vertical]/attachment:right-1">
                      <AttachmentAction
                        variant="secondary"
                        aria-label={`Remove ${img.filename}`}
                        onClick={() => setImages((cur) => cur.filter((i) => i.id !== img.id))}
                      >
                        <XIcon />
                      </AttachmentAction>
                    </AttachmentActions>
                  </Attachment>
                ))}
                {preparing > 0 && (
                  <Attachment orientation="vertical" state="processing" className="w-20 border-0 bg-transparent has-data-[slot=attachment-media]:p-0">
                    <AttachmentMedia>
                      <Spinner />
                    </AttachmentMedia>
                  </Attachment>
                )}
              </div>
            )}
            {imageError && (
              <p role="alert" className="text-xs font-normal text-destructive">
                {imageError}
              </p>
            )}
          </InputGroupAddon>
        )}
        <div className="flex w-full items-end">
          <InputGroupAddon
            align="inline-start"
            className="self-end p-0 has-[>button]:m-0"
          >
            <InputGroupButton
              size="icon-sm"
              variant="ghost"
              aria-label="Attach images"
              title="Attach images"
              disabled={images.length >= MAX_IMAGES}
              onClick={() => fileRef.current?.click()}
            >
              <PlusIcon />
            </InputGroupButton>
          </InputGroupAddon>
          {/* The text is drawn behind the field (markdown marks coloured); the field itself is transparent. */}
          <div className="grid max-h-[40cqh] min-w-0 flex-1 self-center overflow-y-auto">
            <MarkdownBackdrop
              value={value}
              className="pointer-events-none col-start-1 row-start-1 p-0 text-base break-words whitespace-pre-wrap md:text-sm"
            />
            <InputGroupTextarea
              ref={textareaRef}
              value={value}
              onChange={(e) => onChange(e.target.value)}
              // Screenshots (and copied images) come from the clipboard as files; plain text keeps
              // pasting normally, and a paste with an image *and* text leaves the text to the browser.
              onPaste={(e) => {
                const files = [...e.clipboardData.files].filter(isImageFile);
                if (files.length === 0) return;
                if (!e.clipboardData.getData("text/plain")) e.preventDefault();
                void addImages(files);
              }}
              onKeyDown={(e) => {
                if (menuKey(e)) return e.preventDefault();
                if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                  e.preventDefault();
                  formRef.current?.requestSubmit();
                }
              }}
              placeholder="Ask the agent, / for runbooks…"
              aria-label="Message the agent"
              rows={1}
              className="col-start-1 row-start-1 min-h-0 p-0 text-transparent caret-foreground"
            />
          </div>
          <InputGroupAddon
            align="inline-end"
            className="self-end p-0 has-[>button]:m-0"
          >
            {busy && (
              <InputGroupButton
                size="icon-sm"
                variant="ghost"
                aria-label="Stop"
                onClick={onStop}
              >
                <SquareIcon className="fill-current" />
              </InputGroupButton>
            )}
            {(!busy || canSend) && (
              <InputGroupButton
                type="submit"
                size="icon-sm"
                variant="ghost"
                disabled={!canSend}
                aria-label="Send"
              >
                <ArrowUpIcon />
              </InputGroupButton>
            )}
          </InputGroupAddon>
        </div>
      </InputGroup>
      </div>
      {(children || trailing) && (
        <div className="-mt-0.5 flex items-center gap-1">
          {children}
          <span className="ml-auto" />
          {trailing}
        </div>
      )}
    </form>
  );
}
