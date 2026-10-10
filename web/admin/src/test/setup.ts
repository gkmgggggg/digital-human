import '@testing-library/jest-dom/vitest'

// JSDOM has no layout; Radix Select scrolls the focused option in real browsers.
HTMLElement.prototype.scrollIntoView ??= () => {}
