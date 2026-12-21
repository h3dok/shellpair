import { cn } from "cn";

import { Input } from "@/components/ui/input";

/**
 * The one header row of every panel (terminal tile, files, agent, editors): 32px like the tab
 * bar, text-xs, 14px icons. Regular weight everywhere. The right padding is smaller than the
 * left: the icon buttons (28px) carry 7px of their own around the glyph, so the last glyph
 * (the close ×) ends up about as far from the edge as the first icon is on the left. Icon buttons
 * that follow each other are pulled together to 2px, like the buttons of the SFTP toolbar.
 */
export function PanelHeader({ className, ...props }: React.ComponentProps<"div">) {
  return (
    <div
      className={cn(
        "flex h-8 shrink-0 items-center gap-1.5 border-b pl-2 pr-1 text-xs [&_svg:not([class*='size-'])]:size-3.5",
        "[&>[data-slot=button].size-7+[data-slot=button].size-7]:-ml-1",
        className,
      )}
      {...props}
    />
  );
}

/**
 * The header of a sidebar view (hosts, notes, history): its name or its switcher, the full width,
 * at the size of a default button (32px, text-sm) in a 40px row.
 */
export function SidebarPanelHeader({ className, ...props }: React.ComponentProps<"div">) {
  return <PanelHeader className={cn("h-10 gap-0.5 border-b-0 px-2", className)} {...props} />;
}

/**
 * The row under a sidebar view's header: the search box (Esc empties it), then the view's actions
 * (`children`, icon buttons sized and spaced like those of a panel header).
 */
export function SidebarSearch({
  value,
  onValueChange,
  children,
  ...props
}: { value: string; onValueChange: (value: string) => void } & React.ComponentProps<typeof Input>) {
  return (
    <div
      className={cn(
        "flex shrink-0 items-center gap-0.5 pb-1 pl-2 pr-1 [&_svg:not([class*='size-'])]:size-3.5",
        "[&>[data-slot=button].size-7+[data-slot=button].size-7]:-ml-1",
        !children && "pr-2",
      )}
    >
      <Input
        type="search"
        value={value}
        onChange={(e) => onValueChange(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Escape") onValueChange("");
        }}
        className="h-7 min-w-0 flex-1 text-xs md:text-xs"
        {...props}
      />
      {children}
    </div>
  );
}
