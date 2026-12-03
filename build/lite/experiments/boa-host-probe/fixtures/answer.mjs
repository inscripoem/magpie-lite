export async function answer() {
  return (await Promise.resolve(40)) + 2;
}
