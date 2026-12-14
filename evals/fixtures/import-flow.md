# Inventory transfer

`package.json`: `{"dependencies":{"xlsx":"0.18.5"}}`

`client/import.ts`

```ts
export async function upload(file: File) {
  if (!file.name.endsWith(".csv")) throw new Error("CSV required");
  const rows = parseCsv(await file.text());
  for (let i = 0; i < rows.length; i += 250) {
    await postRows(rows.slice(i, i + 250));
  }
}
```

`client/export.ts`

```ts
import { utils, writeFile } from "xlsx";
export function download(rows: unknown[][]) {
  const workbook = utils.book_new();
  utils.book_append_sheet(workbook, utils.aoa_to_sheet(rows), "Inventory");
  writeFile(workbook, "inventory.xlsx");
}
```

`server/inventory.ts`

```ts
export async function importRows(request: Request) {
  const actor = await requireInventoryWriter(request);
  const rows = validateRows(await request.json(), { maxRows: 250 });
  await storeInventory(actor.companyId, rows);
}
```
