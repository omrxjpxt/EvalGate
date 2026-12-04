import Link from "next/link";
import { ChevronLeftIcon } from "@/components/icons";

export default function NotFound() {
  return (
    <div className="wrap">
      <div className="card max-w-[540px] mx-auto mt-12 p-8 space-y-4">
        <code>404 · Not Found</code>
        <h1 className="text-[28px] leading-[1.15]">
          Evaluation run or page not found
        </h1>
        <p className="m leading-[1.5]">
          The requested run ID does not exist in this workspace or has expired.
        </p>
        <div className="pt-2">
          <Link href="/" className="cta">
            <ChevronLeftIcon className="w-3.5 h-3.5" />
            <span>Back to Runs</span>
          </Link>
        </div>
      </div>
    </div>
  );
}
