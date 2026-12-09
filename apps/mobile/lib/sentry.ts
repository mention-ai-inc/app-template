import { useAuth } from "@clerk/clerk-expo";
import * as Sentry from "@sentry/react-native";
import { useEffect } from "react";

const SENTRY_DSN = process.env.EXPO_PUBLIC_SENTRY_DSN ?? "";
const FEATURE_ENVIRONMENT = process.env.EXPO_PUBLIC_FEATURE_ENVIRONMENT ?? "";

export const sentryNavigation = Sentry.reactNavigationIntegration();

Sentry.init({
  dsn: SENTRY_DSN,
  environment: FEATURE_ENVIRONMENT || "production",
  enabled: Boolean(SENTRY_DSN) && !__DEV__,
  integrations: [sentryNavigation],
  tracesSampleRate: 1,
});

export function useSentryIdentity(): void {
  const { userId, orgId } = useAuth();

  useEffect(() => {
    Sentry.setUser(userId ? { id: userId } : null);
    Sentry.setTag("organization_id", orgId ?? undefined);
  }, [userId, orgId]);
}
