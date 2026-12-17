
from rest_framework import serializers

from stations.models import FuelStation


class RouteRequestSerializer(serializers.Serializer):
    start = serializers.CharField(max_length=500, trim_whitespace=True)
    finish = serializers.CharField(max_length=500, trim_whitespace=True)

    profile = serializers.ChoiceField(
        choices=["driving-car"],
        default="driving-car",
        required=False,
    )

    include_full_geometry = serializers.BooleanField(
        default=False,
        required=False,
    )

    geometry_max_points = serializers.IntegerField(
        min_value=10,
        max_value=2000,
        default=500,
        required=False,
    )

    def validate_start(self, value):
        if not value.strip():
            raise serializers.ValidationError("Start location is required.")
        return value.strip()

    def validate_finish(self, value):
        if not value.strip():
            raise serializers.ValidationError("Destination is required.")
        return value.strip()


class VehicleConfigSerializer(serializers.Serializer):
    mpg = serializers.FloatField(min_value=1, max_value=200, default=10)
    tank_capacity_gallons = serializers.FloatField(
        min_value=1, max_value=500, default=50
    )
    max_range_miles = serializers.FloatField(
        min_value=1, max_value=5000, default=500
    )
    max_detour_miles = serializers.FloatField(
        min_value=0, max_value=200, default=15
    )


class OptimizationRequestSerializer(RouteRequestSerializer):
    vehicle = VehicleConfigSerializer(required=False)


class NearbyStationSerializer(serializers.Serializer):
    latitude = serializers.FloatField(min_value=-90, max_value=90)
    longitude = serializers.FloatField(min_value=-180, max_value=180)
    radius_miles = serializers.FloatField(
        min_value=0.1,
        max_value=200,
        default=25,
        required=False,
    )


class FuelStationSearchSerializer(serializers.Serializer):
    q = serializers.CharField(max_length=255, required=False, allow_blank=True)
    city = serializers.CharField(max_length=100, required=False)
    state = serializers.CharField(max_length=2, required=False)
    min_price = serializers.DecimalField(
        max_digits=8, decimal_places=5, required=False
    )
    max_price = serializers.DecimalField(
        max_digits=8, decimal_places=5, required=False
    )

    def validate(self, attrs):
        minimum = attrs.get("min_price")
        maximum = attrs.get("max_price")

        if minimum is not None and maximum is not None and minimum > maximum:
            raise serializers.ValidationError(
                "min_price cannot be greater than max_price."
            )

        if attrs.get("state"):
            attrs["state"] = attrs["state"].strip().upper()

        return attrs


class FuelStationSerializer(serializers.ModelSerializer):
    class Meta:
        model = FuelStation
        fields = [
            "id",
            "opis_id",
            "name",
            "address",
            "city",
            "state",
            "rack_id",
            "price_per_gallon",
            "latitude",
            "longitude",
            "updated_at",
        ]
        read_only_fields = fields
