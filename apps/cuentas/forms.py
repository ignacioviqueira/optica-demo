from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import UserCreationForm
from django.core.exceptions import ValidationError

User = get_user_model()

_INPUT_CLASS = "form-control"


class CamposObligatoriosMixin:
    """Si falta algún campo, suma un aviso general a los errores por campo (HU-01)."""

    def clean(self):
        cleaned = super().clean()
        if any(self.has_error(nombre, "required") for nombre in self.fields):
            self.add_error(None, "Todos los campos son obligatorios.")
        return cleaned


class LoginForm(CamposObligatoriosMixin, forms.Form):
    email = forms.EmailField(
        label="Correo electrónico",
        widget=forms.EmailInput(
            attrs={"class": _INPUT_CLASS, "placeholder": "correo@ejemplo.com", "autofocus": True}
        ),
    )
    password = forms.CharField(
        label="Contraseña",
        widget=forms.PasswordInput(attrs={"class": _INPUT_CLASS, "placeholder": "••••••••"}),
    )


class RegisterForm(CamposObligatoriosMixin, UserCreationForm):
    email = forms.EmailField(
        label="Correo electrónico",
        widget=forms.EmailInput(
            attrs={"class": _INPUT_CLASS, "placeholder": "correo@ejemplo.com"}
        ),
    )
    first_name = forms.CharField(
        label="Nombre",
        max_length=150,
        widget=forms.TextInput(attrs={"class": _INPUT_CLASS}),
    )
    last_name = forms.CharField(
        label="Apellido",
        max_length=150,
        widget=forms.TextInput(attrs={"class": _INPUT_CLASS}),
    )

    error_messages = {
        **UserCreationForm.error_messages,
        "password_mismatch": "Las contraseñas no coinciden.",
    }

    class Meta:
        model = User
        fields = ("email", "first_name", "last_name", "password1", "password2")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["password1"].widget.attrs.update({"class": _INPUT_CLASS})
        self.fields["password2"].widget.attrs.update({"class": _INPUT_CLASS})
        self.fields["password1"].label = "Contraseña"
        self.fields["password2"].label = "Confirmar contraseña"

    def clean_email(self):
        email = self.cleaned_data["email"].lower()
        if User.objects.filter(email=email).exists():
            raise ValidationError("Ya existe una cuenta con ese correo electrónico.")
        return email

    def save(self, commit=True):
        user = super().save(commit=False)
        user.email = self.cleaned_data["email"].lower()
        user.first_name = self.cleaned_data["first_name"]
        user.last_name = self.cleaned_data["last_name"]
        user.rol = User.Rol.CLIENTE
        user.username = self._unique_username(user.email)
        if commit:
            user.save()
        return user

    @staticmethod
    def _unique_username(email):
        base = email.split("@")[0]
        username, n = base, 1
        while User.objects.filter(username=username).exists():
            username = f"{base}{n}"
            n += 1
        return username


class AltaClienteLocalForm(forms.Form):
    """
    Alta de un cliente que compra en el local (la carga Ventas o Gerencia).

    La cuenta queda con rol cliente y SIN contraseña utilizable. Todavía no está
    resuelto cómo la activa el cliente (p. ej. un enlace para elegir contraseña por
    correo, o que Gerencia le asigne una): hasta entonces solo existe para asociarle
    pedidos y no puede iniciar sesión.
    """

    first_name = forms.CharField(label="Nombre", max_length=150)
    last_name = forms.CharField(label="Apellido", max_length=150)
    email = forms.EmailField(label="Correo electrónico")
    telefono = forms.CharField(label="Teléfono (opcional)", max_length=30, required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for campo in self.fields.values():
            campo.widget.attrs["class"] = f"{_INPUT_CLASS} form-control-sm"

    def clean_email(self):
        email = self.cleaned_data["email"].lower()
        if User.objects.filter(email__iexact=email).exists():
            raise ValidationError("Ya existe una cuenta con ese correo electrónico.")
        return email

    def save(self):
        user = User(
            email=self.cleaned_data["email"],
            first_name=self.cleaned_data["first_name"].strip(),
            last_name=self.cleaned_data["last_name"].strip(),
            telefono=self.cleaned_data["telefono"].strip(),
            rol=User.Rol.CLIENTE,
            username=RegisterForm._unique_username(self.cleaned_data["email"]),
        )
        user.set_unusable_password()
        user.save()
        return user
