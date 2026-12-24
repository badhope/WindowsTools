import {
  BookOpen,
  Bot,
  Brain,
  Cpu,
  Database,
  HardDrive,
  Plug,
  Puzzle,
  Sparkles,
  Workflow,
  type LucideIcon,
} from 'lucide-react';
import { cn } from '@/lib/utils';

export type BigRobotIconVariant =
  | 'bot'
  | 'processor'
  | 'knowledge'
  | 'memory'
  | 'plugin'
  | 'mcp'
  | 'skill'
  | 'workflow'
  | 'provider'
  | 'embedding'
  | 'local';

const VARIANTS: Record<
  BigRobotIconVariant,
  { icon: LucideIcon; gradient: string }
> = {
  bot: {
    icon: Bot,
    gradient: 'from-[#1677ff] via-[#1268e8] to-[#0b4fd6]',
  },
  processor: {
    icon: Cpu,
    gradient: 'from-[#0b6fd6] via-[#0f7ae8] to-[#22a7f0]',
  },
  knowledge: {
    icon: BookOpen,
    gradient: 'from-[#0e7ad8] via-[#1689e8] to-[#22b8f0]',
  },
  memory: {
    icon: Brain,
    gradient: 'from-[#0b5fd6] via-[#2c7ff2] to-[#4bb8ff]',
  },
  plugin: {
    icon: Puzzle,
    gradient: 'from-[#1266e8] via-[#1677ff] to-[#36a5f5]',
  },
  mcp: {
    icon: Plug,
    gradient: 'from-[#0f6ad8] via-[#1683ea] to-[#2ab3f2]',
  },
  skill: {
    icon: Sparkles,
    gradient: 'from-[#0b6fd6] via-[#1c85ed] to-[#3cc0f5]',
  },
  workflow: {
    icon: Workflow,
    gradient: 'from-[#0b63d6] via-[#0d7de8] to-[#2cb7f2]',
  },
  provider: {
    icon: Sparkles,
    gradient: 'from-[#1268e8] via-[#1677ff] to-[#38a8f5]',
  },
  embedding: {
    icon: Database,
    gradient: 'from-[#0b6fd6] via-[#0f86e8] to-[#2bb8f0]',
  },
  local: {
    icon: HardDrive,
    gradient: 'from-[#0c5ed2] via-[#146fe0] to-[#2ca5ee]',
  },
};

const SIZES = {
  xs: 'size-4 rounded-[4px] [&_svg]:size-2.5',
  sm: 'size-5 rounded-md [&_svg]:size-3',
  md: 'size-7 rounded-[7px] [&_svg]:size-4',
  lg: 'size-10 rounded-xl [&_svg]:size-5',
} as const;

interface BigRobotEntityIconProps {
  variant: BigRobotIconVariant;
  size?: keyof typeof SIZES;
  className?: string;
  title?: string;
}

/**
 * Unified BigRobot entity tile. Replaces the upstream console's OS-dependent
 * emoji / generic robot avatars with one deep-sea-blue icon family.
 */
export function BigRobotEntityIcon({
  variant,
  size = 'sm',
  className,
  title,
}: BigRobotEntityIconProps) {
  const { icon: Icon, gradient } = VARIANTS[variant];
  return (
    <span
      title={title}
      aria-hidden={title ? undefined : true}
      className={cn(
        'inline-flex shrink-0 items-center justify-center bg-gradient-to-br text-white shadow-sm shadow-blue-600/20 ring-1 ring-inset ring-white/25',
        gradient,
        SIZES[size],
        className,
      )}
    >
      <Icon strokeWidth={2.1} />
    </span>
  );
}

interface BigRobotProviderIconProps {
  requester?: string;
  baseUrl?: string;
  name?: string;
  className?: string;
}

/** Provider-family icon: embedding / local / external API all use the brand tile. */
export function BigRobotProviderIcon({
  requester,
  baseUrl,
  name,
  className,
}: BigRobotProviderIconProps) {
  const variant: BigRobotIconVariant = /embed|rerank/i.test(requester || '')
    ? 'embedding'
    : /127\.0\.0\.1|localhost/i.test(baseUrl || '')
      ? 'local'
      : 'provider';
  return (
    <BigRobotEntityIcon
      variant={variant}
      size="lg"
      title={name}
      className={className}
    />
  );
}