"use client";

import { use } from "react";

import { ProductOverview } from "@/components/products/ProductOverview";

export default function ProductPage({ params }: { params: Promise<{ productId: string }> }) {
  const { productId } = use(params);
  return <ProductOverview productId={productId} />;
}
