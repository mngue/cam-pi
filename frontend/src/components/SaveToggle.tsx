import { Star } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

interface Props {
  saved: boolean;
  onToggle: (saved: boolean) => void;
  className?: string;
}

/** Star button that flags a recording as saved: it is never deleted. */
export function SaveToggle({ saved, onToggle, className }: Props) {
  const label = saved ? "Unsave recording" : "Save recording";
  return (
    <Button
      variant="ghost"
      size="icon-sm"
      className={className}
      onClick={() => onToggle(!saved)}
      aria-pressed={saved}
      aria-label={label}
      title={saved ? "Saved: protected from deletion" : "Save from deletion"}
    >
      <Star
        className={cn(
          saved ? "fill-primary text-primary" : "text-muted-foreground",
        )}
      />
    </Button>
  );
}
