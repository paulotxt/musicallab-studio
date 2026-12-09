// The package ships no type declarations (npm signalsmith-stretch 1.3.2).
declare module "signalsmith-stretch" {
  interface SignalsmithStretchFactory {
    (context: BaseAudioContext, options?: AudioWorkletNodeOptions): Promise<AudioWorkletNode>;
    /** URL of the worklet module; when unset the package builds a blob: URL. */
    moduleUrl?: string;
  }
  const SignalsmithStretch: SignalsmithStretchFactory;
  export default SignalsmithStretch;
}
