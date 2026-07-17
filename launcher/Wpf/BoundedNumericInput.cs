using System.Globalization;
using System.Numerics;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;

namespace PalworldUIDPalEditor.Wpf;

/// <summary>
/// Applies exact, theme-neutral numeric input limits to an ordinary TextBox.
/// Binding-originated values are deliberately left untouched so an unknown
/// future/legacy value can be opened and round-tripped without silent damage.
/// Keyboard and paste edits are constrained before they reach the view model.
/// </summary>
internal static class BoundedNumericInput
{
    public static readonly DependencyProperty IsEnabledProperty =
        DependencyProperty.RegisterAttached(
            "IsEnabled",
            typeof(bool),
            typeof(BoundedNumericInput),
            new PropertyMetadata(false, OnIsEnabledChanged));

    public static readonly DependencyProperty MinimumProperty =
        DependencyProperty.RegisterAttached(
            "Minimum",
            typeof(decimal),
            typeof(BoundedNumericInput),
            new PropertyMetadata(decimal.MinValue));

    public static readonly DependencyProperty MaximumProperty =
        DependencyProperty.RegisterAttached(
            "Maximum",
            typeof(decimal),
            typeof(BoundedNumericInput),
            new PropertyMetadata(decimal.MaxValue));

    public static readonly DependencyProperty DecimalPlacesProperty =
        DependencyProperty.RegisterAttached(
            "DecimalPlaces",
            typeof(int),
            typeof(BoundedNumericInput),
            new PropertyMetadata(0));

    public static void SetIsEnabled(DependencyObject target, bool value) =>
        target.SetValue(IsEnabledProperty, value);

    public static bool GetIsEnabled(DependencyObject target) =>
        (bool)target.GetValue(IsEnabledProperty);

    public static void SetMinimum(DependencyObject target, decimal value) =>
        target.SetValue(MinimumProperty, value);

    public static decimal GetMinimum(DependencyObject target) =>
        (decimal)target.GetValue(MinimumProperty);

    public static void SetMaximum(DependencyObject target, decimal value) =>
        target.SetValue(MaximumProperty, value);

    public static decimal GetMaximum(DependencyObject target) =>
        (decimal)target.GetValue(MaximumProperty);

    public static void SetDecimalPlaces(DependencyObject target, int value) =>
        target.SetValue(DecimalPlacesProperty, value);

    public static int GetDecimalPlaces(DependencyObject target) =>
        (int)target.GetValue(DecimalPlacesProperty);

    private static void OnIsEnabledChanged(
        DependencyObject dependencyObject,
        DependencyPropertyChangedEventArgs args)
    {
        if (dependencyObject is not TextBox textBox)
        {
            throw new InvalidOperationException(
                "BoundedNumericInputはTextBoxにだけ指定できます。");
        }
        if ((bool)args.NewValue)
        {
            textBox.PreviewTextInput += OnPreviewTextInput;
            textBox.PreviewKeyDown += OnPreviewKeyDown;
            CommandManager.AddPreviewExecutedHandler(textBox, OnPreviewExecuted);
            DataObject.AddPastingHandler(textBox, OnPaste);
        }
        else
        {
            textBox.PreviewTextInput -= OnPreviewTextInput;
            textBox.PreviewKeyDown -= OnPreviewKeyDown;
            CommandManager.RemovePreviewExecutedHandler(textBox, OnPreviewExecuted);
            DataObject.RemovePastingHandler(textBox, OnPaste);
        }
    }

    private static void OnPreviewTextInput(object sender, TextCompositionEventArgs args)
    {
        if (sender is not TextBox textBox || textBox.IsReadOnly || !textBox.IsEnabled)
        {
            return;
        }
        string candidate = ReplaceSelection(textBox, args.Text);
        CandidateDecision decision = Evaluate(textBox, candidate, out string replacement);
        if (decision == CandidateDecision.Accept)
        {
            return;
        }
        args.Handled = true;
        if (decision == CandidateDecision.Replace)
        {
            SetText(textBox, replacement);
        }
    }

    private static void OnPreviewKeyDown(object sender, KeyEventArgs args)
    {
        if (sender is not TextBox textBox || textBox.IsReadOnly || !textBox.IsEnabled ||
            args.Key is not (Key.Back or Key.Delete))
        {
            return;
        }
        string candidate = TextAfterDelete(textBox, args.Key);
        CandidateDecision decision = Evaluate(textBox, candidate, out string replacement);
        if (decision == CandidateDecision.Accept)
        {
            return;
        }
        args.Handled = true;
        if (decision == CandidateDecision.Replace)
        {
            SetText(textBox, replacement);
        }
    }

    private static void OnPreviewExecuted(object sender, ExecutedRoutedEventArgs args)
    {
        if (sender is not TextBox textBox || textBox.IsReadOnly || !textBox.IsEnabled ||
            args.Command != ApplicationCommands.Cut || textBox.SelectionLength <= 0)
        {
            return;
        }

        // Cut is an editing command rather than a TextInput/Back/Delete event.
        // Without this preview check, removing only the decimal point from a
        // bounded value could turn it into a number above the configured cap.
        string candidate = ReplaceSelection(textBox, string.Empty);
        CandidateDecision decision = Evaluate(textBox, candidate, out string replacement);
        if (decision == CandidateDecision.Accept)
        {
            return;
        }
        args.Handled = true;
        if (decision == CandidateDecision.Replace)
        {
            SetText(textBox, replacement);
        }
    }

    private static void OnPaste(object sender, DataObjectPastingEventArgs args)
    {
        if (sender is not TextBox textBox || textBox.IsReadOnly || !textBox.IsEnabled)
        {
            return;
        }
        if (!args.SourceDataObject.GetDataPresent(DataFormats.UnicodeText, true))
        {
            args.CancelCommand();
            return;
        }
        string inserted = args.SourceDataObject.GetData(DataFormats.UnicodeText, true)
            as string ?? string.Empty;
        string candidate = ReplaceSelection(textBox, inserted);
        CandidateDecision decision = Evaluate(textBox, candidate, out string replacement);
        if (decision == CandidateDecision.Accept)
        {
            return;
        }
        args.CancelCommand();
        if (decision == CandidateDecision.Replace)
        {
            SetText(textBox, replacement);
        }
    }

    private static CandidateDecision Evaluate(
        TextBox textBox,
        string candidate,
        out string replacement) =>
        EvaluateCandidate(
            candidate,
            GetMinimum(textBox),
            GetMaximum(textBox),
            GetDecimalPlaces(textBox),
            out replacement);

    internal static CandidateDecision EvaluateCandidate(
        string candidate,
        decimal minimum,
        decimal maximum,
        int decimalPlaces,
        out string replacement)
    {
        replacement = string.Empty;
        if (minimum > maximum || decimalPlaces < 0 || decimalPlaces > 28)
        {
            return CandidateDecision.Reject;
        }
        if (candidate.Length == 0)
        {
            return CandidateDecision.Accept;
        }
        if (candidate == "." && decimalPlaces > 0)
        {
            replacement = "0.";
            return CandidateDecision.Replace;
        }
        if (candidate.Any(character =>
                character is not (>= '0' and <= '9') && character != '.'))
        {
            return CandidateDecision.Reject;
        }

        int decimalPoint = candidate.IndexOf('.');
        if (decimalPlaces == 0 && decimalPoint >= 0)
        {
            return CandidateDecision.Reject;
        }
        if (decimalPoint >= 0)
        {
            if (candidate.IndexOf('.', decimalPoint + 1) >= 0 ||
                candidate.Length - decimalPoint - 1 > decimalPlaces)
            {
                return CandidateDecision.Reject;
            }
        }

        if (decimalPlaces == 0)
        {
            if (!BigInteger.TryParse(
                    candidate,
                    NumberStyles.None,
                    CultureInfo.InvariantCulture,
                    out BigInteger integer))
            {
                return CandidateDecision.Reject;
            }
            BigInteger lower = new(minimum);
            BigInteger upper = new(maximum);
            if (integer < lower)
            {
                replacement = minimum.ToString("0", CultureInfo.InvariantCulture);
                return CandidateDecision.Replace;
            }
            if (integer > upper)
            {
                replacement = maximum.ToString("0", CultureInfo.InvariantCulture);
                return CandidateDecision.Replace;
            }
            return CandidateDecision.Accept;
        }

        if (!decimal.TryParse(
                candidate,
                NumberStyles.AllowDecimalPoint,
                CultureInfo.InvariantCulture,
                out decimal number))
        {
            return CandidateDecision.Reject;
        }
        if (number < minimum)
        {
            replacement = minimum.ToString(CultureInfo.InvariantCulture);
            return CandidateDecision.Replace;
        }
        if (number > maximum)
        {
            replacement = maximum.ToString(CultureInfo.InvariantCulture);
            return CandidateDecision.Replace;
        }
        return CandidateDecision.Accept;
    }

    private static string ReplaceSelection(TextBox textBox, string inserted)
    {
        int start = Math.Clamp(textBox.SelectionStart, 0, textBox.Text.Length);
        int length = Math.Clamp(textBox.SelectionLength, 0, textBox.Text.Length - start);
        return textBox.Text.Remove(start, length).Insert(start, inserted);
    }

    private static string TextAfterDelete(TextBox textBox, Key key)
    {
        int start = Math.Clamp(textBox.SelectionStart, 0, textBox.Text.Length);
        int length = Math.Clamp(textBox.SelectionLength, 0, textBox.Text.Length - start);
        if (length > 0)
        {
            return textBox.Text.Remove(start, length);
        }
        if (key == Key.Back && start > 0)
        {
            return textBox.Text.Remove(start - 1, 1);
        }
        if (key == Key.Delete && start < textBox.Text.Length)
        {
            return textBox.Text.Remove(start, 1);
        }
        return textBox.Text;
    }

    private static void SetText(TextBox textBox, string value)
    {
        textBox.SetCurrentValue(TextBox.TextProperty, value);
        textBox.GetBindingExpression(TextBox.TextProperty)?.UpdateSource();
        textBox.CaretIndex = value.Length;
        textBox.SelectionLength = 0;
    }
}

internal enum CandidateDecision
{
    Accept,
    Replace,
    Reject,
}
