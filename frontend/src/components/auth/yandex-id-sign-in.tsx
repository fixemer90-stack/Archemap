export function YandexIdSignIn() {
  return (
    <a
      href="/api/v1/auth/oauth/yandex/start"
      className="mx-auto flex min-h-11 w-fit max-w-full items-center rounded-2xl focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-ring"
    >
      {/* Keep the official artwork at its original proportions. */}
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img
        src="/brand/yandex-id/sign-in-m.svg"
        width={228}
        height={44}
        alt="Войти с Яндекс ID"
        className="h-auto max-w-full"
      />
    </a>
  );
}
