import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";

const SUBJECTS = {
  human: { label: "Human", icon: "/human.jpeg" },
  cat: { label: "Cat", icon: "/cat.jpeg" },
} as const;

export function SubjectBadge({
  subject,
  iconOnly = false,
}: {
  subject: keyof typeof SUBJECTS;
  iconOnly?: boolean;
}) {
  const { label, icon } = SUBJECTS[subject];
  return (
    <Badge
      variant="secondary"
      className={cn("gap-1 pl-0.5", iconOnly && "px-0.5")}
      title={label}
    >
      <img
        src={icon}
        alt={iconOnly ? label : ""}
        className="size-4 rounded-full object-cover"
      />
      {!iconOnly && label}
    </Badge>
  );
}
