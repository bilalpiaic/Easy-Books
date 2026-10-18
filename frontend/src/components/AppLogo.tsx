import { cn } from "@/lib/utils"

type AppLogoProps = {
  size?: number
  className?: string
}

/** Canonical Easy-Books mark (brushed-gold EB) — login, chrome, PWA. */
export default function AppLogo({ size = 48, className }: AppLogoProps) {
  return (
    <img
      src="/icons/icon-512.png"
      alt=""
      width={size}
      height={size}
      draggable={false}
      className={cn("inline-block select-none", className)}
    />
  )
}
