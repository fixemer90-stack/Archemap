"use client";

import { useState } from "react";
import { Loader2 } from "lucide-react";

import { Button } from "@/components/ui/button";
import { ApiError } from "@/lib/api-client";
import { createSubscriptionCheckout } from "@/lib/api/payments";

const PLUS_PLAN_CODE = "astrotype_plus_monthly";

function getBillingReturnUrl(): string {
  const url = new URL("/billing", window.location.origin);
  url.searchParams.set("checkout", "return");
  return url.toString();
}

function getCheckoutErrorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (
      error.status === 503 &&
      error.data &&
      typeof error.data === "object" &&
      "code" in error.data &&
      error.data.code === "checkout_disabled"
    ) {
      return "Оплата временно недоступна. Попробуйте позже.";
    }
    if (error.status === 401) {
      return "Чтобы оформить Плюс, войдите в аккаунт.";
    }
    return error.message || "Не удалось создать оплату.";
  }

  if (error instanceof Error && error.message) {
    return error.message;
  }

  return "Не удалось создать оплату.";
}

export function BillingCheckoutButton() {
  const [isLoading, setIsLoading] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  async function handleCheckout() {
    setIsLoading(true);
    setErrorMessage(null);

    try {
      const payment = await createSubscriptionCheckout({
        plan_code: PLUS_PLAN_CODE,
        return_url: getBillingReturnUrl(),
      });

      if (!payment.confirmation_url) {
        throw new Error("Платёж создан, но YooKassa не вернула ссылку оплаты.");
      }

      window.location.assign(payment.confirmation_url);
    } catch (error) {
      setErrorMessage(getCheckoutErrorMessage(error));
      setIsLoading(false);
    }
  }

  return (
    <div className="mt-7 space-y-3">
      <Button
        className="h-auto min-h-11 w-full whitespace-normal text-center"
        type="button"
        onClick={handleCheckout}
        disabled={isLoading}
        aria-busy={isLoading}
      >
        {isLoading ? (
          <>
            <Loader2 className="mr-2 h-4 w-4 animate-spin" />
            Открываем оплату…
          </>
        ) : (
          "Оформить Плюс"
        )}
      </Button>
      {errorMessage ? (
        <p
          className="text-xs leading-5 text-error [overflow-wrap:anywhere]"
          role="alert"
        >
          {errorMessage}
        </p>
      ) : null}
    </div>
  );
}
