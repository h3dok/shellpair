import * as React from "react"
import { cn } from "cn"

import { Button } from "@/components/ui/button"

/** A row of quick replies: it scrolls sideways when they do not fit. */
function Suggestions({ className, ...props }: React.ComponentProps<"div">) {
  return (
    <div
      data-slot="suggestions"
      className={cn(
        "flex scroll-fade-x scrollbar-none gap-2 overflow-x-auto overscroll-x-contain",
        className
      )}
      {...props}
    />
  )
}

/** One quick reply: its label is the message. A filled pill that wraps when its text is long. */
function Suggestion({
  className,
  variant = "outline",
  size = "sm",
  ...props
}: React.ComponentProps<typeof Button>) {
  return (
    <Button
      data-slot="suggestion"
      variant={variant}
      size={size}
      className={cn(
        "h-auto min-h-6 max-w-full shrink-0 rounded-full bg-background px-2.5 py-0.5 whitespace-normal hover:bg-muted dark:bg-background dark:hover:bg-muted",
        className
      )}
      {...props}
    />
  )
}

export { Suggestions, Suggestion }
