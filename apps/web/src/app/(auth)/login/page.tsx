import { Suspense } from "react";

import { LoginFlow } from "./LoginFlow";

export const metadata = { title: "Sign in · IntelBook" };

export default function LoginPage() {
  return (
    <Suspense>
      <LoginFlow />
    </Suspense>
  );
}
