export { JellyAvatar, type JellyAvatarHandle, type JellyAvatarProps } from './ui/JellyAvatar';
export { SpeechBubble, type SpeechBubbleProps } from './ui/SpeechBubble';
export { JellyFallback, type JellyFallbackProps } from './ui/JellyFallback';

export {
  EXPRESSIONS,
  EXPRESSION_STATES,
  isValidExpression,
  type ExpressionMetadata,
  type JellyExpressionId,
} from './expressions/states';

export {
  JELLY_THEMES,
  JELLY_THEME_LIST,
  QUALITY_PRESETS,
  DEFAULT_JELLY_SETTINGS,
  loadJellySettings,
  saveJellySettings,
  type BubbleRenderMode,
  type BuiltinThemeId,
  type JellyQualityOptions,
  type JellyQualityPreset,
  type JellySavedSettings,
  type JellyThemeId,
  type JellyThemePalette,
  type TextureQualityMode,
} from './model/themes';
