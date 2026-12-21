import {
  Activity,
  BookOpen,
  ChartLine,
  Cloud,
  Container,
  Database,
  Gauge,
  GitBranch,
  Globe,
  HardDrive,
  type LucideIcon,
  Mail,
  Network,
  Router,
  Server,
  Settings,
  Shield,
} from "lucide-react";
import type { SVGProps } from "react";

/**
 * The icons a host's web link can have (`WebLink.icon` is the key). The backend stores the name
 * only, so an icon can be added here without touching it; an unknown name shows the globe.
 */
export const WEB_ICONS: Record<string, { icon: LucideIcon; label: string }> = {
  globe: { icon: Globe, label: "Website" },
  activity: { icon: Activity, label: "Monitoring" },
  "chart-line": { icon: ChartLine, label: "Graphs" },
  gauge: { icon: Gauge, label: "Dashboard" },
  settings: { icon: Settings, label: "Admin panel" },
  server: { icon: Server, label: "Server" },
  database: { icon: Database, label: "Database" },
  "hard-drive": { icon: HardDrive, label: "Storage" },
  network: { icon: Network, label: "Network" },
  router: { icon: Router, label: "Router" },
  shield: { icon: Shield, label: "Security" },
  mail: { icon: Mail, label: "Mail" },
  cloud: { icon: Cloud, label: "Cloud" },
  container: { icon: Container, label: "Containers" },
  "git-branch": { icon: GitBranch, label: "Git" },
  "book-open": { icon: BookOpen, label: "Docs" },
};

export function WebIcon({ name }: { name: string }) {
  const Icon = (WEB_ICONS[name] ?? WEB_ICONS.globe).icon;
  return <Icon />;
}

/**
 * The "add host" icon, in lucide's style (24px grid, 2px stroke, round caps): a monitor on a stand
 * with a plus in the top-right corner (next to lucide's `FolderPlus`).
 * Without a `size-*` class they take their size from the surrounding button or menu, like
 * lucide icons.
 */
function Icon(props: SVGProps<SVGSVGElement>) {
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      width="24"
      height="24"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      {...props}
    />
  );
}

export function HostPlusIcon(props: SVGProps<SVGSVGElement>) {
  return (
    <Icon {...props}>
      <path d="M13 4H5a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-3" />
      <path d="M11 16v4" />
      <path d="M7 20h8" />
      <path d="M19 2v6" />
      <path d="M16 5h6" />
    </Icon>
  );
}
