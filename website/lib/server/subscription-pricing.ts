import type { SupabaseClient } from "@supabase/supabase-js";

export type SubscriptionInterval = "monthly" | "yearly";

export type SubscriptionCheckoutTerms = {
  amountKsh: number;
  durationMonths: 1 | 2 | 12;
  description: string;
};

export const MONTHLY_RENEWAL_PRICE_KSH = 3000;
export const MONTHLY_INTRO_PRICE_KSH = 4500;
export const YEARLY_PRICE_KSH = 25000;

/**
 * A customer is new until a paid billing record proves that they have
 * successfully purchased a plan. Failed or abandoned attempts, promo
 * redemptions, and workspace subscription timestamps are not purchases.
 */
export async function canUseMonthlyIntroOffer(
  admin: SupabaseClient,
  ownerId: string,
): Promise<boolean> {
  const { data: paidPayment, error } = await admin
    .from("billing_payments")
    .select("id")
    .eq("owner_id", ownerId)
    .eq("status", "paid")
    .limit(1)
    .maybeSingle();

  if (error) {
    throw new Error("Could not verify new-customer offer eligibility.");
  }

  return !paidPayment;
}

export function getSubscriptionCheckoutTerms(
  interval: SubscriptionInterval,
  useMonthlyIntroOffer: boolean,
): SubscriptionCheckoutTerms {
  if (interval === "yearly") {
    return {
      amountKsh: YEARLY_PRICE_KSH,
      durationMonths: 12,
      description: "Podcasti yearly subscription (12 months)",
    };
  }

  if (useMonthlyIntroOffer) {
    return {
      amountKsh: MONTHLY_INTRO_PRICE_KSH,
      durationMonths: 2,
      description: "Podcasti new-customer offer (2 months)",
    };
  }

  return {
    amountKsh: MONTHLY_RENEWAL_PRICE_KSH,
    durationMonths: 1,
    description: "Podcasti monthly subscription (1 month)",
  };
}
