"use client";

import { useEffect, useState } from "react";

import { FormField } from "@/components/common/FormField";
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";

export interface PendingAction {
  label: string;
  title: string;
  body: string;
  destructive?: boolean;
  /** For actions that cannot be undone: the text the Admin must type to confirm. */
  typeToConfirm?: string;
  /** Receives what was typed, when `typeToConfirm` is set. */
  run: (typed: string) => void;
}

const same = (a: string, b: string) => a.trim().toLowerCase() === b.trim().toLowerCase();

/** Every admin action is confirmed first, saying what will happen. */
export function ConfirmAction({
  action,
  busy,
  onCancel,
}: {
  action: PendingAction | null;
  busy: boolean;
  onCancel: () => void;
}) {
  const [typed, setTyped] = useState("");
  useEffect(() => setTyped(""), [action]);
  const confirmed = !action?.typeToConfirm || same(typed, action.typeToConfirm);

  return (
    <AlertDialog open={action !== null} onOpenChange={(open) => (open || busy ? undefined : onCancel())}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>{action?.title}</AlertDialogTitle>
          <AlertDialogDescription>{action?.body}</AlertDialogDescription>
        </AlertDialogHeader>
        {action?.typeToConfirm ? (
          <FormField
            id="type-to-confirm"
            label={`Type ${action.typeToConfirm} to confirm`}
            autoComplete="off"
            placeholder="Type the email address"
            spellCheck={false}
            value={typed}
            onChange={(e) => setTyped(e.target.value)}
          />
        ) : null}
        <AlertDialogFooter>
          <AlertDialogCancel disabled={busy}>Cancel</AlertDialogCancel>
          {/* A plain button: the dialog stays open until the request finishes. */}
          <Button
            variant={action?.destructive ? "destructive" : "default"}
            disabled={busy || !confirmed}
            onClick={() => action?.run(typed)}
          >
            {busy ? "Working…" : action?.label}
          </Button>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
