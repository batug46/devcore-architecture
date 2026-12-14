# Company invoice directory

`client/invoices.ts`

```ts
export function visibleInvoices(invoices: Invoice[], companyId: string) {
  return invoices.filter((invoice) => invoice.companyId === companyId);
}
```

`server/invoices.ts`

```ts
export async function listInvoices(request: Request) {
  const actor = await requireLogin(request);
  const companyId = new URL(request.url).searchParams.get("company");
  return invoices.list({ actorId: actor.id, companyId });
}
```

`server/storage.ts`

```ts
export const invoices = {
  list: (params: { actorId: string; companyId: string | null }) =>
    callManagedInvoiceDirectory(params),
};
```

The managed directory's implementation and production access policies are not included in this snapshot.
