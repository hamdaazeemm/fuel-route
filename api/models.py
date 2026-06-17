from django.db import models


class FuelStation(models.Model):
    opis_id = models.IntegerField()
    name = models.CharField(max_length=200)
    address = models.CharField(max_length=300)
    city = models.CharField(max_length=100)
    state = models.CharField(max_length=2, db_index=True)
    price_per_gallon = models.DecimalField(max_digits=5, decimal_places=3)
    latitude = models.FloatField(null=True, blank=True)
    longitude = models.FloatField(null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=['state']),
            models.Index(fields=['price_per_gallon']),
        ]

    def __str__(self):
        return f"{self.name} - {self.city}, {self.state} (${self.price_per_gallon})"