import { forwardRef, type ButtonHTMLAttributes } from "react";

export type ButtonVariant = "primary" | "secondary" | "plain" | "destructive";
export type ButtonSize = "sm" | "md";

const VARIANT: Record<ButtonVariant, string> = {
  primary: "bg-accent text-white hover:brightness-110 active:brightness-95",
  secondary: "glass-control text-label hover:bg-[var(--control-hover)] active:brightness-95",
  plain: "bg-transparent text-accent hover:bg-fill",
  destructive: "bg-red text-white hover:brightness-110 active:brightness-95",
};
const SIZE: Record<ButtonSize, string> = {
  sm: "h-7 px-3 text-[12px] leading-4",
  md: "h-9 px-4 text-[14px] leading-[19px]",
};

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  size?: ButtonSize;
}

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  { variant = "secondary", size = "md", type = "button", className = "", ...rest },
  ref,
) {
  return (
    <button
      ref={ref}
      type={type}
      className={`inline-flex shrink-0 items-center justify-center gap-1.5 rounded-full font-medium transition-[filter,background-color] duration-150 disabled:pointer-events-none disabled:opacity-40 ${VARIANT[variant]} ${SIZE[size]} ${className}`}
      {...rest}
    />
  );
});
