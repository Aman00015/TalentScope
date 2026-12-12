import { Slot } from "@radix-ui/react-slot"
import { cva, type VariantProps } from "class-variance-authority"
import { clsx, type ClassValue } from "clsx"
import type { ComponentProps } from "react"
import { twMerge } from "tailwind-merge"

function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs))
}

const buttonVariants = cva(
  "inline-flex items-center justify-center gap-2 rounded-lg text-sm font-semibold transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary disabled:pointer-events-none disabled:opacity-50 [&_svg]:size-4",
  {
    variants: {
      variant: {
        default: "bg-primary text-white shadow-sm hover:bg-primary-hover",
        outline: "border border-line bg-white text-ink shadow-xs hover:bg-paper",
        ghost: "text-muted hover:bg-tint hover:text-ink",
      },
      size: { default: "h-11 px-4", small: "h-9 px-3" },
    },
    defaultVariants: { variant: "default", size: "default" },
  },
)

// shadcn/ui Button, with variants sized and themed for this application.
export function Button({
  className, variant = "default", size = "default", type = "button", asChild = false, ...props
}: ComponentProps<"button"> & VariantProps<typeof buttonVariants> & { asChild?: boolean }) {
  const Component = asChild ? Slot : "button"
  return <Component
    data-slot="button"
    data-variant={variant}
    data-size={size}
    type={asChild ? undefined : type}
    className={cn(buttonVariants({ variant, size }), className)}
    {...props}
  />
}
