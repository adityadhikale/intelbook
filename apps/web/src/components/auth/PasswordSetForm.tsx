"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { Lock } from "lucide-react";
import { useForm } from "react-hook-form";
import { z } from "zod";

import { FormError, FormField } from "@/components/common/FormField";
import { Button } from "@/components/ui/button";

// The API applies the full policy (common passwords, email name); these checks just give
// quick feedback (PLAN.md §5.1).
export const newPasswordSchema = z
  .object({
    password: z
      .string()
      .min(12, "Use at least 12 characters.")
      .max(128, "Use at most 128 characters."),
    confirm: z.string(),
  })
  .refine((v) => v.password === v.confirm, {
    message: "The passwords do not match.",
    path: ["confirm"],
  });

export type NewPassword = z.infer<typeof newPasswordSchema>;

export const PASSWORD_HINT =
  "At least 12 characters. A few unrelated words make a strong, memorable password.";

export function PasswordSetForm({
  onSubmit,
  pending,
  serverError,
  fieldError,
  submitLabel = "Set password",
}: {
  onSubmit: (password: string) => void;
  pending: boolean;
  serverError?: string | null;
  fieldError?: string | null;
  submitLabel?: string;
}) {
  const form = useForm<NewPassword>({
    resolver: zodResolver(newPasswordSchema),
    defaultValues: { password: "", confirm: "" },
  });
  const { errors } = form.formState;
  return (
    <form className="grid gap-4" noValidate onSubmit={form.handleSubmit((v) => onSubmit(v.password))}>
      <FormError message={serverError} />
      <FormField
        id="password"
        label="New password"
        placeholder="Choose a new password"
        type="password"
        icon={Lock}
        autoComplete="new-password"
        hint={PASSWORD_HINT}
        error={errors.password?.message ?? fieldError ?? undefined}
        {...form.register("password")}
      />
      <FormField
        id="confirm"
        label="Repeat new password"
        placeholder="Type it again"
        type="password"
        icon={Lock}
        autoComplete="new-password"
        error={errors.confirm?.message}
        {...form.register("confirm")}
      />
      <Button type="submit" size="lg" className="mt-1" disabled={pending}>
        {pending ? "Saving…" : submitLabel}
      </Button>
    </form>
  );
}
