"use client";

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
  run: () => void;
}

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
  return (
    <AlertDialog open={action !== null} onOpenChange={(open) => (open || busy ? undefined : onCancel())}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>{action?.title}</AlertDialogTitle>
          <AlertDialogDescription>{action?.body}</AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel disabled={busy}>Cancel</AlertDialogCancel>
          {/* A plain button: the dialog stays open until the request finishes. */}
          <Button
            variant={action?.destructive ? "destructive" : "default"}
            disabled={busy}
            onClick={() => action?.run()}
          >
            {busy ? "Working…" : action?.label}
          </Button>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
