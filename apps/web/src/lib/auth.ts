import type { EnrollmentConfirmedOut, SessionOut, SignInOut } from "@/api/generated/model";

/** The signed-in session in a sign-in style response, or null when another step is needed. */
export function sessionFrom(result: SignInOut | SessionOut | EnrollmentConfirmedOut): SessionOut | null {
  if (result.accessToken && result.expiresAt && result.user) {
    return {
      accessToken: result.accessToken,
      tokenType: result.tokenType ?? "Bearer",
      expiresAt: result.expiresAt,
      user: result.user,
    };
  }
  return null;
}
