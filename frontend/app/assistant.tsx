"use client";

import { AssistantRuntimeProvider, useLocalRuntime } from "@assistant-ui/react";
import { Thread } from "@/components/assistant-ui/thread";
import { cvAgentAdapter } from "@/lib/cvAgentAdapter";

export const Assistant = () => {
  const runtime = useLocalRuntime(cvAgentAdapter);

  return (
    <AssistantRuntimeProvider runtime={runtime}>
      <div className="h-dvh">
        <Thread />
      </div>
    </AssistantRuntimeProvider>
  );
};
