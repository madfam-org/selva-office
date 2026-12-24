"use client";
import { useEffect } from "react";
import posthog from "posthog-js";
import { usePathname, useSearchParams } from "next/navigation";
import { initPostHog, trackEvent } from "@/lib/analytics/posthog";

/**
 * Starts PostHog and sends one page view per navigation. Renders nothing.
 *
 * Mount it in a <Suspense> of its own and never put page content inside: on a
 * prerendered page, useSearchParams() leaves the whole boundary to the browser.
 */
export function PostHogPageViews() {
  const pathname = usePathname();
  const searchParams = useSearchParams();

  useEffect(() => {
    initPostHog();

    // Capture UTM parameters on first visit
    const params = new URLSearchParams(window.location.search);
    const utmSource = params.get("utm_source");
    if (utmSource && posthog.__loaded) {
      posthog.people.set_once({
        first_utm_source: utmSource,
        first_utm_medium: params.get("utm_medium") || undefined,
        first_utm_campaign: params.get("utm_campaign") || undefined,
      });
    }
  }, []);

  // After the effect above, so the first page view finds PostHog started.
  useEffect(() => {
    trackEvent("$pageview");
  }, [pathname, searchParams]);

  return null;
}
