import type { HTMLAttributes } from 'react'

declare module 'react' {
  namespace JSX {
    interface IntrinsicElements {
      'model-viewer': HTMLAttributes<HTMLElement> & { src?: string; poster?: string; alt?: string; [flag: string]: unknown }
    }
  }
}
