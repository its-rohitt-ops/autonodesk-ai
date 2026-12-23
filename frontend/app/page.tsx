import Link from "next/link";

/** Root: send agents to the console, logged-out browsers to login. */
export default function HomePage() {
  return (
    <main className="mx-auto max-w-xl px-6 py-24 text-center">
      <h1 className="text-3xl font-bold">CloudDesk Support Console</h1>
      <p className="mt-3 text-slate-600">
        Run the AI workflow on a ticket, inspect every step, and approve anything that spends money
        or changes an account.
      </p>
      <div className="mt-8 flex justify-center gap-3">
        <Link href="/dashboard" className="rounded-md bg-blue-700 px-4 py-2 font-medium text-white">
          Open console
        </Link>
        <Link href="/login" className="rounded-md bg-white px-4 py-2 font-medium ring-1 ring-inset ring-slate-300">
          Sign in
        </Link>
      </div>
    </main>
  );
}
