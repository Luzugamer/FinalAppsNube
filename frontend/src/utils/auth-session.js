// A rejected, older request must not erase a session renewed by MFA.
export function shouldEndSession(error, currentToken) {
  if (error.response?.status !== 401) return false;
  const path = (error.config?.url || "").split("?")[0];
  if (["/auth/login", "/auth/mfa/verify-login"].some((endpoint) => path.endsWith(endpoint))) return false;
  const headers = error.config?.headers;
  const attempted = headers?.Authorization ?? headers?.authorization ?? headers?.get?.("Authorization");
  return !currentToken || attempted === `Bearer ${currentToken}`;
}
